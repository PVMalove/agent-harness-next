import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { conflictsText, updateCommand } from "../../harness/console/frontend/src/update/format";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, jobReply, screenPage } from "./fake-socket";
import CATALOG from "./fixtures/update-catalog.json";
import DIFF from "./fixtures/update-harness-diff.json";
import FACTS from "./fixtures/update-harness-facts.json";
import OPEN from "./fixtures/open-project.json";
import UPDATE from "./fixtures/update-harness.json";

function answer(socket: FakeSocket, type: string, value: unknown) {
  const request = socket.request(type);
  act(() => socket.reply(screenPage(request.id, type, JSON.stringify(value), { cached: false, age: 0 })));
  return request;
}

function renderPage(facts: unknown = UPDATE) {
  window.location.hash = "#/update-harness";
  const client = createConsoleClient({
    url: "ws://127.0.0.1:1/ws",
    WebSocket: FakeSocket,
    timers: new ManualClock(),
    probeHealth: async () => false,
  });
  render(
    <LanguageProvider>
      <App client={client} />
    </LanguageProvider>,
  );
  const socket = FakeSocket.last;
  act(() => socket.open());
  const request = answer(socket, "update_harness.snapshot", facts);
  answer(socket, "open_project.snapshot", OPEN);
  const catalog = socket.sent.find((body) => body.type === "job.catalog");
  if (catalog) act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, ...CATALOG }));
  return { socket, request };
}

const content = () => document.querySelector("main#content")?.textContent ?? "";
const starts = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "job.start");
const run = () => document.querySelector("#update-run") as HTMLButtonElement;
const command = () => document.querySelector("#update-plan-command")?.textContent;
const fileTab = (name: string) => act(() => fireEvent.click(document.querySelector(`#update-file-tab-${name}-button`)!));
const mode = (name: string) => act(() => fireEvent.click(screen.getByRole("radio", { name })));
const openFile = (path: string) => act(() => fireEvent.click(document.querySelector(`#update-diff [data-path="${path}"]`) as HTMLElement));
const rows = () => [...document.querySelectorAll<HTMLElement>("#update-diff .ds-upd-file")];
const choose = (name: string) => act(() => fireEvent.click(within(document.querySelector("#update-decision") as HTMLElement).getByRole("button", { name })));

describe("the Update Harness route (v4 R3, variant 3)", () => {
  beforeEach(() => FakeSocket.reset());

  test("lays out the mode strip over two islands: the files and the selected file", () => {
    renderPage();
    const page = document.querySelector('[data-section="Update Harness"]') as HTMLElement;
    expect(page.querySelector(".ds-page-head .ds-sub")?.textContent).toBe("Предпросмотр изменений в управляемых файлах · запуск только после подтверждения");
    expect(page.querySelectorAll(".ds-page-head .ds-head-actions > *")).toHaveLength(1);
    const strip = document.querySelector("#update-modes-card") as HTMLElement;
    const grid = document.querySelector(".ds-upd-grid") as HTMLElement;
    expect(strip.compareDocumentPosition(grid) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect([...grid.children].map((child) => child.id)).toEqual(["update-diff", "update-diff-view"]);
    expect(document.querySelector("#update-versions .ds-upd-versions")?.textContent).toBe("1.5.1 → 2.0.0");
    expect(document.querySelector("#update-versions .ds-upd-versions")?.getAttribute("title")).toContain("Скиллов: 32");
    expect([...document.querySelectorAll("#update-versions > .ds-upd-pill")].map((pill) => pill.textContent)).toEqual(["1 конфликт · 7 расхождений", "Ledger format v3 → v4"]);
    expect([...document.querySelectorAll(".ds-upd-mode")].map((card) => [card.querySelector("b")?.textContent, card.querySelector(".ds-upd-pill")?.textContent])).toEqual([
      ["Обычное", "безопасно"],
      ["С перезаписью управляемых", "перезапись"],
      ["Выбранные seed-файлы", "выборочно"],
    ]);
    expect(screen.getByRole("radio", { name: "Обычное" })).toHaveProperty("checked", true);
    expect([...document.querySelectorAll("#update-diff-view [role=tab]")].map((tab) => tab.textContent)).toEqual(["1Изменения", "2Seed0/2", "3Миграция store"]);
    expect(command()).toBe("harness update /work/project");
    expect(run().disabled).toBe(false);
  });

  test("lists the files by drift group with the filter pills, the unchanged count and the line counts", () => {
    renderPage();
    expect(document.querySelector("#update-diff .ds-upd-title .ds-upd-pill")?.textContent).toBe("7");
    expect(document.querySelector("#update-diff .ds-upd-faint")?.textContent).toBe("255 без изменений");
    expect([...document.querySelectorAll("#update-diff [data-kind]")].map((group) => [group.getAttribute("data-kind"), group.querySelector("h3")?.textContent])).toEqual([
      ["conflict", "Конфликт"],
      ["package_changed", "Обновятся"],
      ["added", "Добавятся"],
      ["local_changed", "Ваши правки"],
      ["seed_differing", "Seed-файлы"],
    ]);
    const developer = document.querySelector('#update-diff [data-path=".harness/orchestration/roles/developer.md"]') as HTMLElement;
    expect([developer.querySelector("b")?.textContent, developer.querySelector("small")?.textContent, developer.querySelector(".ds-upd-stat")?.textContent]).toEqual([
      "developer.md",
      ".harness/orchestration/roles",
      "+2 −2",
    ]);
    expect([...document.querySelectorAll("#update-diff .ds-upd-fpill")].map((pill) => pill.textContent)).toEqual([
      "Все 7",
      "Конфликт1",
      "Обновятся и добавятся3",
      "Остальные изменения1",
      "Seed 2",
    ]);
    act(() => fireEvent.click(document.querySelector('#update-diff [data-filter="seed"]')!));
    expect(rows().map((row) => row.dataset.path)).toEqual([".harness/instructions/git-workflow.md", ".harness/project.json"]);
    expect(document.querySelector("#update-diff .ds-upd-title .ds-upd-pill")?.textContent).toBe("2");
    // The open file follows the filter: the first visible file.
    expect(document.querySelector("#update-diff-view .ds-upd-title code")?.textContent).toBe(".harness/instructions/git-workflow.md");
    expect(document.querySelector("#update-diff-view .ds-upd-pill-mono")?.textContent).toBe("+5 −2");
  });

  test("the first file is open and only the open file's diff is read", () => {
    const { socket, request } = renderPage();
    expect(request).toMatchObject({ force: false });
    const first = rows()[0]!;
    expect(first.getAttribute("aria-pressed")).toBe("true");
    expect(socket.sent.filter((body) => body.type === "update_harness.diff").map((body) => body.path)).toEqual([first.dataset.path]);
    openFile("AGENTS.md");
    const diff = answer(socket, "update_harness.diff", DIFF);
    expect(diff).toEqual({ id: diff.id, type: "update_harness.diff", path: "AGENTS.md" });
    expect(FACTS.diff.filter((fact) => !content().includes(fact))).toEqual([]);
    expect(document.querySelector(".ds-upd-add")?.textContent).toBe("+Package rule.\n");
    expect(document.querySelector(".ds-upd-del")?.textContent).toBe("-Local rule.\n");
    expect([...document.querySelectorAll(".ds-upd-hunk")].map((line) => line.textContent?.trim())).toEqual([
      "--- проект/AGENTS.md",
      "+++ после обновления/AGENTS.md",
      "@@ -1,3 +1,3 @@",
    ]);
    expect(document.querySelector("#update-diff-view .ds-upd-pill-mono")?.textContent).toBe("+1 −1");
  });

  test("the decision strip of a conflict and of a seed file maps only to the real update modes", () => {
    renderPage();
    openFile("AGENTS.md");
    expect(document.querySelector("#update-decision")?.textContent).toContain("выберите стратегию для локальных правок");
    choose("Взять версию пакета");
    expect(command()).toBe("harness update /work/project --force-managed-files");
    expect(screen.getByRole("radio", { name: "С перезаписью управляемых" })).toHaveProperty("checked", true);
    choose("Оставить мой файл");
    expect(command()).toBe("harness update /work/project");
    openFile(".harness/project.json");
    expect(document.querySelector("#update-decision")?.textContent).toContain("выберите, перезаписать ли seed-шаблоном");
    choose("Взять версию пакета");
    expect(command()).toBe("harness update /work/project --force-seed-file .harness/project.json");
    expect(document.querySelector("#update-file-tab-seed-button")?.textContent).toBe("2Seed1/2");
    choose("Оставить мой файл");
    expect(run().disabled).toBe(true);
    // A file the update only replaces needs no decision.
    openFile(".agents/skills/tdd/SKILL.md");
    expect(document.querySelector("#update-decision")).toBeNull();
  });

  test("the command follows the mode and the seed selection; the seed switches work only in the seed mode", () => {
    renderPage();
    mode("С перезаписью управляемых");
    expect(command()).toBe("harness update /work/project --force-managed-files");
    fileTab("seed");
    const locked = screen.getByRole("switch", { name: ".harness/project.json" });
    expect(locked.getAttribute("aria-disabled")).toBe("true");
    expect(document.getElementById(locked.getAttribute("aria-describedby")!)?.textContent).toContain("Seed-режим не активен");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Включить режим Seed" })));
    expect(screen.getByRole("radio", { name: "Выбранные seed-файлы" })).toHaveProperty("checked", true);
    expect(command()).toBe("harness update /work/project --force-seed-file <выберите файлы>");
    expect(run().disabled).toBe(true);
    expect(document.querySelector("#update-run-reason")?.textContent).toBe("Отметьте хотя бы один файл");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Выбрать все" })));
    expect(document.querySelector("#update-seed-count")?.textContent).toBe("Отмечено 2 из 2");
    expect(command()).toBe(
      "harness update /work/project --force-seed-file .harness/project.json --force-seed-file .harness/instructions/git-workflow.md",
    );
    expect(run().disabled).toBe(false);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Снять" })));
    expect(document.querySelector("#update-seed-count")?.textContent).toBe("Отмечено 0 из 2");
    expect(conflictsText(3, "ru")).toBe("3 конфликта");
    expect(conflictsText(11, "ru")).toBe("11 конфликтов");
    expect(updateCommand("update", "/w/a b", [])).toBe("harness update '/w/a b'");
  });

  test("«Обновить» opens the confirmation; cancelling starts nothing, confirming starts one job", () => {
    const { socket } = renderPage();
    expect(document.querySelector("#update-result")).toBeNull();
    act(() => fireEvent.click(run()));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("update")).toBeTruthy();
    expect(dialog.textContent).toContain("Обычное обновление остановится: 1 конфликт");
    act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" })));
    expect(starts(socket)).toEqual([]);
    mode("Выбранные seed-файлы");
    fileTab("seed");
    act(() => fireEvent.click(screen.getByRole("switch", { name: ".harness/project.json" })));
    act(() => fireEvent.click(run()));
    dialog = screen.getByRole("dialog");
    act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Запустить" })));
    expect(starts(socket)).toHaveLength(1);
    expect(starts(socket)[0]).toMatchObject({
      command_id: "update-seed-selected",
      values: { paths: ".harness/project.json" },
      confirmed: true,
    });
    const start = socket.request("job.start");
    act(() => socket.reply(jobReply(start.id, "job.start", { command_id: "update-seed-selected", mutating: true })));
    const follow = socket.request("job.subscribe");
    const reads = socket.sent.filter((body) => body.type === "update_harness.snapshot").length;
    act(() =>
      socket.reply(
        jobReply(follow.id, "job.subscribe", { command_id: "update-seed-selected", mutating: true, phase: "completed", done: true, returncode: 0 }),
      ),
    );
    expect(socket.sent.filter((body) => body.type === "update_harness.snapshot")).toHaveLength(reads + 1);
    expect(socket.request("update_harness.snapshot")).toMatchObject({ force: true });
  });

  test("«Проверить заново» re-reads the snapshot", () => {
    const { socket } = renderPage();
    const before = socket.sent.filter((body) => body.type === "update_harness.snapshot").length;
    act(() => fireEvent.click(document.querySelector("#update-recheck")!));
    expect(socket.sent.filter((body) => body.type === "update_harness.snapshot").length).toBe(before + 1);
  });

  test("«Миграция store» shows the plan of a file-ledger project, never a run button", () => {
    renderPage();
    fileTab("migration");
    const panel = document.querySelector("#update-migration") as HTMLElement;
    const steps = [...panel.querySelectorAll(".ds-upd-step")].map((step) => [step.querySelector("b")?.textContent, step.querySelector(".ds-upd-pill")?.textContent]);
    expect(steps).toEqual([
      ["01 · Backup", "ожидает"],
      ["02 · Ledger v3 → v4", "ожидает"],
      ["03 · Cutover", "ожидает"],
      ["04 · Health", "после"],
    ]);
    const facts = Object.fromEntries([...panel.querySelectorAll(".ds-upd-kv-row")].map((row) => [row.querySelector("dt")?.textContent, row.querySelector("dd")?.textContent]));
    expect(facts).toEqual({ Authority: "file-ledger → runtime-store", Generation: "generation-0007", "Audit records": "128 записей" });
    expect(panel.querySelector("button")).toBeNull();
    expect(panel.textContent).toContain("ledger migrate");
  });

  test("a runtime-store project shows schema and cutover done and an honest backup gap", () => {
    renderPage({ ...UPDATE, store: { ...UPDATE.store, authority: "runtime-store", schema: 4, db_schema: 9, cutover_at: "2026-10-27T18:38:00Z" } });
    expect([...document.querySelectorAll("#update-versions > .ds-upd-pill")].map((pill) => pill.textContent)).toContain("Ledger format v4 → v4 · DB v9");
    fileTab("migration");
    const states = [...document.querySelectorAll("#update-migration .ds-upd-step .ds-upd-pill")].map((item) => item.textContent);
    expect(states).toEqual(["нет данных", "выполнено", "выполнено", "после"]);
    expect([...document.querySelectorAll("#update-migration .ds-upd-step b")].map((item) => item.textContent)[1]).toBe("02 · Ledger v4 · DB v9");
    expect(document.querySelector("#update-migration .ds-upd-step small")?.textContent).toBe("факт резервной копии в указателе не хранится");
    expect(document.querySelector("#update-migration .ds-upd-kv dd")?.textContent).toBe("runtime-store");
  });

  test("a clean project says so and a file without line counts shows none", () => {
    renderPage({ ...UPDATE, drift: { state: "clean", unchanged: 259 }, diff_stats: {} });
    expect([...document.querySelectorAll("#update-versions > .ds-upd-pill")].map((pill) => pill.textContent)).toEqual(["Расхождений нет", "Ledger format v3 → v4"]);
    expect(document.querySelector("#update-diff")?.textContent).toContain("Расхождений нет: показывать нечего.");
    expect(document.querySelector("#update-diff .ds-upd-filters")).toBeNull();
  });

  test("a project without the harness cannot be updated", () => {
    renderPage({ ...UPDATE, state: { ...UPDATE.state, installed: false }, drift: null, diff_stats: {} });
    expect(content()).toContain("Харнесс не установлен: нет читаемого .harness/harness.lock");
    expect(run().disabled).toBe(true);
    expect(document.querySelector("#update-run-reason")?.textContent).toBe("Harness не установлен");
  });
});
