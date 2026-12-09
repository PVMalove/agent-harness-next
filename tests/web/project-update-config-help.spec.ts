/* Open Project, Update Harness, Configuration and Help in the real build over a mocked socket that
   serves the committed fixtures: the content of each route at 1440 and 390 px without horizontal
   overflow, with a full-page screenshot attached for manual review; an Update «Обновить» whose
   cancelled confirmation starts nothing; an Open Project copy that sends no request. No
   screenshot baselines (ADR 0029).

   Manual mockup-conformance checklist (docs/design/web-console-mockups):
   #open-project (docs/rfc/web-console-v4.md R4, .harness/.sandboxes/v4/open-project.html)
   - [ ] Title, subtitle and the served project pill (path · version · skills); no KPI strip.
   - [ ] «Схема внедрения» card with five nodes above the pill tabs; the capability node is outlined.
   - [ ] Pill tabs «Проекты» (default, with the count) then «Установка и состав»; «Этап внедрения: N из 5».
   - [ ] «Проекты»: candidate rows with a dot and a pill, the «Другой локальный путь» foot; the details
     with the tracker pill, five check rows and «К установке и составу →» for the served project, the
     copyable `harness console --web <path>` command for another one.
   - [ ] «Установка и состав»: capability cards with a radio, the description and the blockers;
     «План установки» with the command, the quick checks (Офлайн / Онлайн, bar, counts) and «Установить».
   - Deviations: the server never switches project; branch, version and tracker of another candidate
     are not read; the tracker pill shows the tracker kind without the remote URL.
   #update-harness (README «Обновление · шаг 4»)
   - [ ] Versions installed → available with capabilities, skills, managed files.
   - [ ] Three modes: Обычное, С перезаписью управляемых файлов, С перезаписью выбранных seed-файлов.
   - [ ] Diff: file list left, diff right; a click shows the file's changes.
   - [ ] Seed panel: paths, «отмечено N из M», warning, «Выбрать все» / «Снять выбор».
   - [ ] «Что изменится» counts; «Версии» + «Что изменится» one block, «Режим» + «План» the second.
   - [ ] The plan changes command, warning and counters with the mode and the seed selection.
   - [ ] «Обновить» opens the confirmation; «Проверить заново» re-reads the snapshot.
   - [ ] Diff rows are one line each (status, path with ellipsis, kind word), the first file is open.
   - [ ] «Миграция runtime-store» from the store facts and «Результат последнего запуска» from this
     console's update jobs, with an in-panel honest «нет данных».
   #configuration (README «Настройки · шаг 11»)
   - [ ] KPI: project.json, orchestration.json validity, saved versions, runtime store, pending write.
   - [ ] Tabs Обзор / Параметры / JSON / Изменения / История.
   - [ ] Параметры: the wizard with the console recommendation and the AI hints, into the draft only.
   - [ ] JSON editor per file with syntax check; Изменения: the change list and a confirmed apply /
     save as version.
   - [ ] Runtime adapters with a confirmed update.
   - [ ] История: the version list, the JSON of the selected version and «Сохранить текущую
     конфигурацию как версию».
   - Deviations: restore stays in the TUI.
   #help (README «Справка · шаг 12»)
   - [ ] Tabs from the guide sections; intro; hotkeys and safety from the guide text.
   - [ ] Follows the ru/en switch.
   - Deviations: the mockup's fixed KPI counts, quick-link cards and FAQ are not facts of help.snapshot. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page, TestInfo, WebSocketRoute } from "@playwright/test";

type Body = Record<string, unknown>;

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf-8")) as Body;
const HOME = read("home-snapshot.json");
const PAGED: Readonly<Record<string, Body>> = {
  "open_project.snapshot": read("open-project.json"),
  "update_harness.snapshot": read("update-harness.json"),
  "update_harness.diff": read("update-harness-diff.json"),
  "configuration.snapshot": read("configuration.json"),
};
const HELP: Readonly<Record<string, Body>> = { ru: read("help-ru.json"), en: read("help-en.json") };
const CATALOGS: Readonly<Record<string, Body>> = {
  setup: read("setup-catalog.json"),
  update: read("update-catalog.json"),
  configuration: read("configuration-catalog.json"),
};

const send = (ws: WebSocketRoute, body: Body) => ws.send(JSON.stringify({ v: 1, ok: true, ...body }));

async function mockSocket(page: Page) {
  const sent: Body[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((message) => {
      const request = JSON.parse(String(message)) as Body;
      sent.push(request);
      const id = request.id;
      const type = String(request.type);
      if (type === "home.snapshot") {
        send(ws, { id, type, cached: true, age_seconds: 3, snapshot: HOME });
      } else if (type in PAGED || type === "help.snapshot") {
        const text = JSON.stringify(type === "help.snapshot" ? HELP[String(request.language)] : PAGED[type]);
        const cache = type === "update_harness.diff" ? {} : { cached: false, age_seconds: 0 };
        send(ws, { id, type, snapshot_id: 1, text, next: text.length, done: true, ...cache });
      } else if (type === "job.catalog") {
        send(ws, { id, type, ...(CATALOGS[String(request.section)] ?? { commands: [], cancel_reason: "" }) });
      } else if (type === "job.list") {
        send(ws, { id, type, jobs: [] });
      }
    });
  });
  return sent;
}

async function open(page: Page, route: string, width: number, ready: string) {
  await page.clock.install({ time: new Date("2026-11-09T08:00:00Z") });
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.goto(`${base()}/#/${route}`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator(ready).first()).toBeVisible();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
const starts = (sent: Body[]) => sent.filter((body) => body.type === "job.start");

async function shot(page: Page, info: TestInfo, name: string) {
  await info.attach(name, { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });
}

for (const width of [1440, 390]) {
  test(`open project at ${width} px: a copied command sends nothing`, async ({ page }, info) => {
    const sent = await mockSocket(page);
    await open(page, "open-project", width, "#open-project-flow");
    await expect(page.locator("#open-project-flow .ds-op-node")).toHaveCount(5);
    await expect(page.getByRole("tab", { name: /Проекты/ })).toHaveAttribute("aria-selected", "true");
    await expect(page.locator("#open-project-list [data-path]")).toHaveCount(3);
    await page.locator('[data-path="/work/billing"]').click();
    await expect(page.locator("#open-project-command")).toHaveText("harness console --web /work/billing");
    await expect(page.locator("#open-project-detail-checks .ds-op-check")).toHaveCount(2);
    // The title carries only the served project pill; the plan is in the tab «Установка и состав».
    await expect(page.locator(".ds-page-head .ds-head-actions > *")).toHaveCount(1);
    await page.getByRole("tab", { name: /Установка и состав/ }).click();
    await expect(page.locator("#open-project-install-command")).toHaveText("harness update /work/project --capability engineering-suite");
    await page.locator("#open-project-plan").scrollIntoViewIfNeeded();
    await expect(page.locator("#open-project-plan")).toBeInViewport();
    await page.getByRole("tab", { name: /Проекты/ }).click();
    const before = sent.length;
    await page.getByLabel("Путь к локальному Git-проекту").fill("/srv/other");
    await expect(page.locator("#open-project-path-command")).toHaveText("harness console --web /srv/other");
    expect(sent.length).toBe(before);
    expect(sent.filter((body) => "project" in body || "path" in body)).toEqual([]);
    expect(await noOverflow(page)).toBe(true);
    await shot(page, info, `open-project-${width}`);
  });

  test(`update harness at ${width} px: a cancelled confirmation starts nothing`, async ({ page }, info) => {
    const sent = await mockSocket(page);
    await open(page, "update-harness", width, "#update-versions");
    await expect(page.locator('#update-changes .ds-update-count[data-tone="fail"]')).toContainText("в конфликте (нужна перезапись)");
    await expect(page.locator("#update-warning")).toContainText("Обычное обновление остановится: 1 конфликт");
    // One compact line per diff entry (44 px); on a phone the kind may move under the path.
    const rows = await page.locator("#update-diff .ds-diff-file").evaluateAll(
      (items, wide) =>
        items.map((row) => {
          const path = row.querySelector(".ds-diff-path")!.getBoundingClientRect();
          const kind = row.querySelector(".ds-diff-kind")!.getBoundingClientRect();
          return { height: row.getBoundingClientRect().height, sameLine: wide ? Math.abs(path.top - kind.top) < 4 : true };
        }),
      width > 720,
    );
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.filter((row) => row.height > (width > 720 ? 44 : 72) || !row.sameLine)).toEqual([]);
    await page.getByRole("tab", { name: /Миграция/ }).click();
    await expect(page.locator("#update-migration .ds-steps .ds-row")).toHaveCount(4);
    await page.getByRole("tab", { name: /План/ }).click();
    await expect(page.locator("#update-result")).toContainText("Ещё не запускалось");
    await page.locator('#update-diff [data-path="AGENTS.md"]').click();
    await expect(page.locator("#update-diff-view")).toContainText("+Package rule.");
    expect(await noOverflow(page)).toBe(true);
    await shot(page, info, `update-harness-${width}`);
    await page.locator("#update-run").click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText("update");
    await dialog.getByRole("button", { name: "Отмена", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect(starts(sent)).toEqual([]);
  });

  test(`configuration at ${width} px`, async ({ page }, info) => {
    const sent = await mockSocket(page);
    await open(page, "configuration", width, "#configuration-kpi");
    await expect(page.locator("#configuration-adapters")).toContainText("⚠ требует обновления");
    expect(await noOverflow(page)).toBe(true);
    await shot(page, info, `configuration-${width}`);
    await page.getByRole("tab", { name: /JSON$/ }).click();
    await page.getByRole("tab", { name: "project.json" }).click();
    await expect(page.getByRole("textbox", { name: "project.json" })).toHaveValue(/••••••/);
    expect(await noOverflow(page)).toBe(true);
    await shot(page, info, `configuration-editor-${width}`);
    expect(starts(sent)).toEqual([]);
  });

  test(`help at ${width} px`, async ({ page }, info) => {
    await mockSocket(page);
    await open(page, "help", width, "#help-intro");
    await expect(page.getByRole("tab")).toHaveCount(7);
    await expect(page.locator(".ds-tabs-meta")).toHaveText(/help\.snapshot/);
    // The section text is not squeezed into a narrow column (the reviewed 1440x900 defect).
    const width_ = await page.locator("#help-intro").evaluate((element) => element.getBoundingClientRect().width);
    expect(width_).toBeGreaterThan(width > 600 ? 600 : 300);
    expect(await noOverflow(page)).toBe(true);
    for (const name of [/Разделы/, /Клавиши/, /Статусы/, /Безопасность/, /Вопросы/, /Документация/]) {
      await page.getByRole("tab", { name }).click();
      expect(await noOverflow(page)).toBe(true);
    }
    await page.getByRole("tab", { name: /Клавиши/ }).click();
    await expect(page.locator("#help-section-2 table")).toBeVisible();
    const height = await page.evaluate(() => document.documentElement.scrollHeight);
    expect(height).toBeLessThan(6000);
    await shot(page, info, `help-${width}`);
  });
}
