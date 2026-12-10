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
   #update-harness (docs/rfc/web-console-v4.md R3, .harness/.sandboxes/v4/update-harness.html)
   - [ ] Title, subtitle and «Проверить заново»; no KPI strip.
   - [ ] Variant 3: the top island with «installed → available», the drift pill (conflicts first) and
     the store schema pill, the CLI line of the mode and «Обновить»; three mode radio cards in a row.
   - [ ] Two islands below: «Файлы» with the count, «N без изменений», the filter pills and the files
     by group (name over folder, +/− lines); the selected file with its dot, path, meaning, +/− pill.
   - [ ] Pill tabs «Изменения» (diff with the decision strip), «Seed N/M», «Миграция store».
   - [ ] «Обновить» opens the confirmation; cancelling starts nothing.
   - Deviations: a fourth filter pill appears for restored, removed or locally edited files; the
     last update run of this console shows as one line next to the command once there is one.
   #configuration (README «Настройки · шаг 11»)
   - [ ] Pill tabs Обзор / Адаптеры / Параметры / Профили скиллов / Diff и версии; file pills.
   - [ ] Обзор: files with the hook policy and the runtime store, key policies, section commands.
   - [ ] Адаптеры: the managed files with their CLI, the update plan and a confirmed update.
   - [ ] Параметры: the JSON tree, the fields with the console recommendation, the AI chat and the
     live JSON, into the draft only.
   - [ ] Профили скиллов: roles to profiles, the skill set with its dependencies and estimate, and a
     confirmed write of skill-profiles.json.
   - [ ] Diff и версии: the JSON with «Править JSON», the change list with a confirmed apply / save
     as version, the version list and the JSON of the selected version.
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
  "skill_profiles.snapshot": read("skill-profiles.json"),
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
    // Another candidate: its HEAD, its harness config and the note that its checks are not read.
    await expect(page.locator("#open-project-detail-checks .ds-op-check")).toHaveCount(3);
    // The title carries only the served project pill; the plan is in the tab «Установка и состав».
    await expect(page.locator(".ds-page-head .ds-head-actions > *")).toHaveCount(1);
    await page.getByRole("tab", { name: /Установка и состав/ }).click();
    await expect(page.locator("#open-project-install-command")).toHaveText("harness update /work/project --capability engineering-suite");
    // Each capability counts what its resolved install plan brings (open_project.snapshot `contents`).
    await expect(page.locator("#open-project-capability .ds-op-cap-counts")).toHaveText(["349 файлов · 34 скилла · 16 хуков", "205 файлов · 34 скилла · 16 хуков"]);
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
    await expect(page.locator("#update-versions .ds-upd-pill").first()).toHaveText("1 конфликт · 7 расхождений");
    await expect(page.locator("#update-modes-card .ds-upd-mode")).toHaveCount(3);
    await expect(page.locator("#update-plan-command")).toHaveText("harness update /work/project");
    // One compact row per file: the name over its folder, and the line counts on the same line.
    const rows = await page.locator("#update-diff .ds-upd-file").evaluateAll((items) =>
      items.map((row) => {
        const name = row.querySelector("b")!.getBoundingClientRect();
        const stat = row.querySelector(".ds-upd-stat")!.getBoundingClientRect();
        return { height: row.getBoundingClientRect().height, sameLine: stat.top < name.bottom + 14 };
      }),
    );
    expect(rows.length).toBe(7);
    expect(rows.filter((row) => row.height > 50 || !row.sameLine)).toEqual([]);
    await page.locator('#update-diff [data-path="AGENTS.md"]').click();
    await expect(page.locator("#update-diff-view .ds-upd-diff")).toContainText("+Package rule.");
    await expect(page.locator("#update-decision")).toContainText("Решение для файла");
    await page.getByRole("tab", { name: /Миграция store/ }).click();
    await expect(page.locator("#update-migration .ds-upd-step")).toHaveCount(4);
    await page.getByRole("tab", { name: /Seed/ }).click();
    await expect(page.locator("#update-seeds .ds-upd-seed")).toHaveCount(2);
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
    await open(page, "configuration", width, "#configuration-files");
    await page.getByRole("tab", { name: /Адаптеры/ }).click();
    await expect(page.locator("#configuration-adapters")).toContainText("требует обновления");
    expect(await noOverflow(page)).toBe(true);
    await shot(page, info, `configuration-${width}`);
    await page.getByRole("tab", { name: /Diff и версии/ }).click();
    await page.locator("#configuration-json").getByRole("button", { name: "project.json" }).click();
    await page.getByRole("button", { name: "Править JSON" }).click();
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
