/* Repo Map (design v4) in the real build over a mocked socket: the synthetic facts are the TUI
   fixture, the task map is the Context Package fixture, and the real FastAPI process serves the
   production build. */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import FACTS from "./fixtures/repo-map.json";
import TASK from "./fixtures/context-map.json";

const base = () => process.env.CONSOLE_BASE_URL!;
const read = (name: string) => JSON.parse(readFileSync(resolve(__dirname, "fixtures", name), "utf8")) as unknown;
const HOME = read("home-snapshot.json");
const REPORTS = read("reports.json");
const BUILD = {
  command_id: "repo-map-build", title: "Построить Repo Map для показанного HEAD", section: "repo-map",
  reversibility: "reversible", reversibility_label: "✔ обратимо", needs_confirmation: false,
  confirmation_reason: null, typed_confirmation: null, read_only: false, inputs: ["commit"],
  plan_required: false, available: true,
};

async function open(page: Page, width: number) {
  const starts: Record<string, unknown>[] = [];
  const asked: Record<string, unknown>[] = [];
  await page.routeWebSocket("**/ws", (ws) => {
    ws.onMessage((raw) => {
      const request = JSON.parse(String(raw)) as Record<string, unknown>;
      asked.push(request);
      const reply = (body: Record<string, unknown>) => ws.send(JSON.stringify({ v: 1, id: request.id, type: request.type, ok: true, ...body }));
      const paged = (value: unknown, cached = true) => {
        const text = JSON.stringify(value);
        reply({ ...(cached ? { cached: true, age_seconds: 0 } : {}), snapshot_id: 1, text, next: text.length, done: true });
      };
      if (request.type === "home.snapshot") reply({ cached: true, age_seconds: 0, snapshot: HOME });
      if (request.type === "repo_map.snapshot") paged(FACTS);
      if (request.type === "reports.snapshot") paged(REPORTS);
      if (request.type === "context_package.map") paged(TASK, false);
      if (request.type === "job.catalog") reply({ section: "repo-map", commands: [BUILD], cancel_reason: "Отмена останавливает команду; уже внесённые изменения не откатываются." });
      if (request.type === "job.list") reply({ jobs: [] });
      if (request.type === "job.start") {
        starts.push(request);
        reply({ job: { id: "map-1", command_id: "repo-map-build", mutating: true, phase: "completed", cursor: 1,
          done: true, truncated: false, returncode: 0, error: "", output: [{ channel: "stdout", text: JSON.stringify(FACTS.map) }] } });
      }
    });
  });
  await page.setViewportSize({ width, height: width > 600 ? 900 : 844 });
  await page.goto(`${base()}/#/repo-map`);
  await expect(page.locator("#connection-state")).toHaveAttribute("data-status", "connected");
  await expect(page.locator("#repo-file h2")).toHaveText("pkg/core.py");
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  return { starts, asked };
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);

for (const width of [1440, 390]) {
  test(`Repo Map tabs, task mode and rebuild confirmation at ${width} px`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const { starts, asked } = await open(page, width);
    expect(await noOverflow(page)).toBe(true);
    await expect(page.locator("#repo-tabs-bar [role=tab]")).toHaveText(["1Файлы и символыхабы", "2RAG-память4 adr", "3Граф связей и хабы4"]);
    await page.getByRole("searchbox", { name: "Поиск файла, пути или символа" }).fill("cli");
    await expect(page.locator("#repo-list .ds-rm-row")).toHaveCount(1);

    await page.getByRole("tab", { name: /Граф связей/ }).click();
    await expect(page.locator("#repo-edges tbody tr")).toHaveCount(4);
    await expect(page.locator("#repo-hubs")).toContainText("core.py");
    expect(await noOverflow(page)).toBe(true);

    await page.getByRole("tab", { name: /RAG-память/ }).click();
    await expect(page.locator("#repo-memory-sources [data-source]")).toHaveCount(6);
    expect(await noOverflow(page)).toBe(true);

    await page.getByRole("tab", { name: /Файлы и символы/ }).click();
    await page.getByRole("searchbox", { name: "Поиск файла, пути или символа" }).fill("");
    expect(asked.some((body) => body.type === "context_package.map")).toBe(false);
    await page.locator("#repo-mode").getByRole("button", { name: "По задаче" }).click();
    await expect(page.locator("#repo-task")).toHaveValue("b-887");
    await expect(page.locator("#repo-list .ds-rm-grp").first()).toContainText("Seeds · шаг 0");
    expect(asked.find((body) => body.type === "context_package.map")).toMatchObject({ batch: "b-887" });
    expect(await noOverflow(page)).toBe(true);

    await page.locator("#repo-mode").getByRole("button", { name: "Общий" }).click();
    await page.getByRole("button", { name: "Перестроить HEAD", exact: true }).click();
    await expect(page.getByRole("dialog")).toContainText("offline parser bundle");
    await page.getByRole("dialog").getByRole("button", { name: "Отмена", exact: true }).click();
    expect(starts).toHaveLength(0);
    await page.getByRole("button", { name: "Перестроить HEAD", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Запустить", exact: true }).click();
    await expect.poll(() => starts.length).toBe(1);
    expect(starts[0]).toMatchObject({ command_id: "repo-map-build", client: "browser", confirmed: true, values: { commit: FACTS.head } });
    expect(await noOverflow(page)).toBe(true);
    expect(errors).toEqual([]);
  });
}

test("Repo Map switches ru/en in place and exports the actual map", async ({ page }) => {
  await open(page, 1440);
  await page.locator("#language-toggle").click();
  await expect(page.locator("#repo-tabs-bar [role=tab]")).toHaveText(["1Files and symbolshubs", "2RAG memory4 adr", "3Graph and hubs4"]);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export", exact: true }).first().click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("repo-map-aaaaaaaaaaaa.json");
  const stream = await file.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  expect(JSON.parse(Buffer.concat(chunks).toString())).toEqual(FACTS.map);
});

test("the real server reports absent HEAD without offering a build", async ({ page }) => {
  await page.goto(`${base()}/?token=${process.env.CONSOLE_TOKEN!}`);
  await page.goto(`${base()}/#/repo-map`);
  await expect(page.getByText("HEAD не найден", { exact: true })).toBeVisible({ timeout: 60000 });
  await expect(page.getByRole("button", { name: "Перестроить HEAD", exact: true })).toBeDisabled();
});
