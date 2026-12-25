import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { CAPABILITY_TEXT, STAGES, openCommand, shellQuote } from "../../harness/console/frontend/src/project/format";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import CATALOG from "./fixtures/setup-catalog.json";
import FACTS from "./fixtures/open-project-facts.json";
import OPEN from "./fixtures/open-project.json";
import HOME from "./fixtures/home-snapshot.json";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

function renderPage(value: unknown = OPEN, home: unknown = HOME) {
  window.location.hash = "#/open-project";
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
  if (home) {
    const asked = socket.request("home.snapshot");
    act(() => socket.reply({ v: 1, id: asked.id, type: "home.snapshot", ok: true, cached: false, age_seconds: 0, snapshot: home }));
  }
  const request = socket.request("open_project.snapshot");
  act(() => socket.reply(screenPage(request.id, "open_project.snapshot", JSON.stringify(value), { cached: true, age: 2 })));
  const catalog = socket.sent.find((body) => body.type === "job.catalog");
  if (catalog) act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, ...CATALOG }));
  return { socket, request };
}

const content = () => document.querySelector("main#content")?.textContent ?? "";
const starts = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "job.start");
// The page's own requests and the shell's (its event feed and the context facts); no other type.
const SENT_TYPES = new Set([
  "open_project.snapshot",
  "job.catalog",
  "job.list",
  "job.start",
  "job.subscribe",
  "orchestration.subscribe",
  "home.snapshot",
]);

const tab = (id: "projects" | "install") => document.querySelector(`#open-project-tab-${id}-button`) as HTMLElement;
const panel = (id: "projects" | "install") => document.querySelector(`#open-project-tab-${id}`) as HTMLElement;
const select = (path: string) => act(() => fireEvent.click(document.querySelector(`[data-path="${path}"]`) as HTMLElement));
const nodes = () =>
  [...document.querySelectorAll("#open-project-flow .ds-op-node")].map((node) => [
    node.querySelector(".ds-op-node-top")?.textContent?.replace(/(пройдено|внимание|ошибка|не проверено)$/, ""),
    node.querySelector(".ds-op-node-value")?.textContent,
    node.querySelector(".ds-op-node-sub")?.textContent,
    node.querySelector(".ds-dot")?.getAttribute("data-tone"),
  ]);

describe("the Project route (v4 R4)", () => {
  beforeEach(() => FakeSocket.reset());

  test("shows every fact the TUI shows for the served project and its candidates", () => {
    const { request, socket } = renderPage();
    expect(request).toMatchObject({ type: "open_project.snapshot", force: false });
    expect(Object.keys(request).sort()).toEqual(["force", "id", "type"]);
    // The details show one candidate at a time: the facts are gathered over every selection.
    let seen = content();
    for (const item of OPEN.candidates) {
      select(item.path);
      seen += content();
      // Another candidate gets its own start command; the served one needs none.
      expect(document.querySelector("#open-project-command")?.textContent ?? null).toBe(item.current ? null : item.command);
    }
    // The v4 design drops the five-step wizard (the stage reads «Этап внедрения: N из 5», its name in
    // the title) and splits the plan summary's first line into the scheme («Git найден») and the
    // plan pill («действие: обновление»). A TUI status glyph is a dot on the page.
    const split = new Set<string>([...STAGES, "Git-проект найден · действие: обновление", OPEN.candidates[0]!.command]);
    const missing = (FACTS as string[]).filter((fact) => !split.has(fact) && !seen.includes(fact.replace(/^[✔⚠✖○] /, "")));
    expect(missing).toEqual([]);
    expect(document.querySelector("#open-project-stage")?.getAttribute("title")).toBe("Предварительные проверки");
    expect(document.querySelector("#open-project-plan .ds-op-pill")?.textContent).toBe("действие: обновление");
    expect(socket.sent.filter((body) => !SENT_TYPES.has(String(body.type)))).toEqual([]);
    const current = document.querySelector('#navigation a[aria-current="page"]');
    expect(current?.getAttribute("href")).toBe("#/open-project");
  });

  test("the pill tabs read «Проекты» then «Установка и состав»; «Проекты» is open by default and both stay mounted", () => {
    renderPage();
    const tabs = [...document.querySelectorAll("#open-project-tabs [role=tab]")];
    expect(tabs.map((item) => [item.querySelector(".ds-pipe-label")?.textContent, item.getAttribute("aria-selected")])).toEqual([
      ["Проекты", "true"],
      ["Установка и состав", "false"],
    ]);
    expect(tab("projects").querySelector(".ds-pipe-badge")?.textContent).toBe("3");
    expect(document.querySelector("#open-project-tabs .ds-pipe")).not.toBeNull();
    expect(document.querySelector("#open-project-stage")?.textContent).toBe("Этап внедрения: 2 из 5");
    expect([panel("projects").hidden, panel("install").hidden]).toEqual([false, true]);
    // The hidden tab keeps its content, so its install button and choice survive a switch.
    expect(panel("install").querySelector("#open-project-plan")).not.toBeNull();
    expect(panel("projects").querySelector("#open-project-list")).not.toBeNull();
    act(() => fireEvent.click(tab("install")));
    expect([panel("projects").hidden, panel("install").hidden]).toEqual([true, false]);
    expect(tab("install").getAttribute("aria-selected")).toBe("true");
    act(() => fireEvent.click(tab("projects")));
    // «К установке и составу →» of the served project opens the second tab.
    act(() => fireEvent.click(screen.getByRole("button", { name: "К установке и составу →" })));
    expect(panel("install").hidden).toBe(false);
  });

  test("the scheme card above the tabs has five nodes from the snapshots and follows the chosen capability", () => {
    renderPage();
    const flow = document.querySelector("#open-project-flow") as HTMLElement;
    expect(flow.querySelector("h2")?.textContent).toBe("Схема внедрения");
    expect(flow.querySelector(".ds-panel-meta")?.textContent).toBe("проект → harness → capability → runtime → проверки");
    expect(flow.compareDocumentPosition(document.querySelector("#open-project-tabs")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(nodes()).toEqual([
      ["01 · Проект", "project", "Git найден · GitHub", "ok"],
      ["02 · Harness", "1.5.1", "232 файла · обновление", "ok"],
      ["03 · Capability", "engineering-suite", "Задачи, QA и ручная настройка project.json", "ok"],
      ["04 · Runtime", "ledger v3", "generation-1a2b3c4d · audit 1240", "idle"],
      ["05 · Проверки", "42 / 56", "2 ош · 1 вним → Диагностика", "warn"],
    ]);
    expect(flow.querySelector('[data-node="checks"] a')?.getAttribute("href")).toBe("#/diagnostics");
    expect(flow.querySelector("[data-focus]")?.getAttribute("data-node")).toBe("capability");
    act(() => fireEvent.click(tab("install")));
    act(() => fireEvent.click(screen.getByRole("radio", { name: /backend-orchestration/ })));
    expect(nodes()[2]).toEqual(["03 · Capability", "backend-orchestration", "заблокировано: 1", "err"]);
  });

  test("without the Home snapshot the scheme says «нет данных» instead of a number", () => {
    renderPage(OPEN, null);
    expect(nodes().map(([, value]) => value)).toEqual(["project", "нет данных", "engineering-suite", "нет данных", "нет данных"]);
    expect(document.querySelector("#open-project-checks")?.textContent).toContain("нет данных · снимок Главной ещё не получен");
  });

  test("the title carries the served project pill only: path · version · skills", () => {
    renderPage();
    const actions = [...document.querySelectorAll(".ds-page-head .ds-head-actions > *")];
    expect(actions.map((item) => item.id)).toEqual(["open-project-served"]);
    expect(actions[0]!.textContent).toBe("/work/project · 1.5.1 · 32 скилла");
    expect(actions[0]!.querySelector(".ds-dot-ok")).not.toBeNull();
    // The v4 page has no KPI strip and no wizard stepper.
    expect(document.querySelector("#open-project-facts, #open-project-steps")).toBeNull();
    expect(document.querySelectorAll("main#content .ds-legacy-island")).toHaveLength(1);
    expect(document.querySelector("main#content .ds-legacy-island .ds-panel")).toBeNull();
  });

  test("the project list marks each candidate and has the local path foot", () => {
    const { socket } = renderPage();
    const list = document.querySelector("#open-project-list") as HTMLElement;
    expect(list.querySelector(".ds-chip")?.textContent).toBe("3 найдено");
    expect(list.querySelector(".ds-panel-meta")?.textContent).toBe("один проект на сервер");
    const rows = [...list.querySelectorAll("[data-path]")];
    expect(rows.map((row) => [row.querySelector("b")?.textContent, row.querySelector("code")?.textContent, row.querySelector(".ds-dot")?.getAttribute("data-tone"), row.querySelector(".ds-op-pill")?.textContent, row.getAttribute("aria-selected")])).toEqual([
      ["project", "/work/project", "ok", "Открыт", "true"],
      ["billing", "/work/billing", "idle", "Harness есть", "false"],
      ["new service", "/work/new service", "warn", "Не установлен", "false"],
    ]);
    // A mark is spoken too, not only coloured.
    expect(rows[1]!.querySelector(".ds-sr")?.textContent).toBe("Harness есть");
    expect(list.querySelector(".ds-op-foot-head")?.textContent).toBe("Другой локальный путьбез чтения Git");
    const field = screen.getByLabelText("Путь к локальному Git-проекту");
    expect(field.className).toBe("ds-input");
    const before = socket.sent.length;
    act(() => fireEvent.change(field, { target: { value: "relative/path" } }));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Проверить" })));
    expect(document.querySelector("#open-project-path-status")?.textContent).toBe("Нужен абсолютный путь");
    act(() => fireEvent.change(field, { target: { value: "/srv/other" } }));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Проверить" })));
    expect(document.querySelector("#open-project-path-status")?.textContent).toBe("Путь выглядит корректно · откройте его своей командой");
    expect(socket.sent.length).toBe(before);
  });

  test("another path becomes a copyable command in the browser; nothing is sent", () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { socket } = renderPage();
    const before = socket.sent.length;
    act(() => fireEvent.change(screen.getByLabelText("Путь к локальному Git-проекту"), { target: { value: "/srv/it's here" } }));
    expect(document.querySelector("#open-project-path-command")?.textContent).toBe("harness console --web '/srv/it'\"'\"'s here'");
    act(() => fireEvent.click(document.querySelector("#open-project-path-copy") as HTMLElement));
    expect(writeText).toHaveBeenCalledWith("harness console --web '/srv/it'\"'\"'s here'");
    expect(socket.sent.length).toBe(before);
    expect(shellQuote("")).toBe("''");
    expect(openCommand("/work/project")).toBe("harness console --web /work/project");
  });

  test("the details of the served project show its tracker and five checks; another one shows its file facts", () => {
    renderPage();
    const detail = () => document.querySelector("#open-project-detail") as HTMLElement;
    expect(detail().querySelector(".ds-panel-title")?.textContent).toBe("projectОткрыт/work/project");
    expect(detail().querySelector(".ds-panel-end .ds-op-pill")?.textContent).toBe("GitHub (github.com/acme/project)");
    // Every check row has a dot with its spoken word, never a colour alone.
    const checks = () =>
      [...detail().querySelectorAll("#open-project-detail-checks .ds-op-check")].map((row) => [
        row.querySelector("b")?.textContent,
        row.querySelector(".ds-dot")?.getAttribute("data-tone"),
        row.querySelector(".ds-sr")?.textContent,
        row.querySelector("small")?.textContent,
      ]);
    expect(checks()).toEqual([
      ["Git repository", "ok", "пройдено", "/work/project · feature/issue-7"],
      ["Harness config", "ok", "пройдено", ".harness/project.json найден · 1.5.1"],
      ["Capability", "ok", "пройдено", "backend-orchestration, engineering-suite"],
      ["Skills snapshot", "warn", "внимание", "32 скилла · drift 3"],
      ["Локальные правки", "ok", "пройдено", "нет локальных правок"],
    ]);
    expect(detail().textContent).toContain("Этот проект уже обслуживается текущей консолью.");
    select("/work/billing");
    expect(checks()).toEqual([
      ["Git repository", "ok", "пройдено", "/work/billing · feature/issue-12-billing · 4c1d9e07"],
      ["Harness config", "ok", "пройдено", "Harness установлен · 1.5.0"],
      ["Состояние и проверки", "idle", "не проверено", "снимок читает только проект текущего сервера"],
    ]);
    // A linked worktree is marked as one instead of its tracker.
    expect(detail().querySelector(".ds-panel-end")?.textContent).toBe("Git worktree");
    select("/work/new service");
    expect(checks()[0]).toEqual(["Git repository", "idle", "не проверено", "HEAD не прочитан"]);
    expect(checks()[1]).toEqual(["Harness config", "warn", "внимание", "Harness не установлен"]);
    expect(detail().querySelector(".ds-panel-end")?.textContent).toBe("");
    expect(detail().textContent).toContain("Команда запуска для другой консоли");
    expect(screen.queryByRole("button", { name: "К установке и составу →" })).toBeNull();
  });

  test("the capability cards carry their description, install mark and the footer", () => {
    renderPage();
    const cards = [...document.querySelectorAll("#open-project-capability .ds-op-cap")];
    expect(cards.map((card) => [card.querySelector("b")?.textContent, card.querySelector("small")?.textContent, card.querySelector(".ds-op-pill")?.textContent ?? null, card.getAttribute("data-on")])).toEqual([
      ["Backend backend-orchestration", "Workflow и роли; добавляет orchestration.json", "блокер: 1", "false"],
      ["Workflow engineering-suite", "Задачи, QA и ручная настройка project.json", "установлено", "true"],
    ]);
    expect(document.querySelector("#open-project-capability .ds-panel-end")?.textContent).toBe("выбор capability");
    expect(document.querySelector("#open-project-capability-footer")?.textContent).toBe(CAPABILITY_TEXT["engineering-suite"]![2]);
    const catalog = JSON.parse(readFileSync(resolve(__dirname, "../../harness/CAPABILITIES.json"), "utf-8")) as Record<string, unknown>;
    expect(Object.keys(catalog).filter((id) => !(id in CAPABILITY_TEXT))).toEqual([]);
  });

  test("each capability card counts the files, skills and hooks its resolved install plan brings", () => {
    const counts = () => [...document.querySelectorAll("#open-project-capability .ds-op-cap")].map((card) => card.querySelector(".ds-op-cap-counts")?.textContent ?? null);
    renderPage();
    expect(counts()).toEqual(["349 файлов · 34 скилла · 16 хуков", "205 файлов · 34 скилла · 16 хуков"]);
    FakeSocket.reset();
    document.body.innerHTML = "";
    // A capability the package could not resolve has no counts: no zero is made up for it.
    renderPage({ ...OPEN, contents: { "engineering-suite": { files: 1, skills: 1, hooks: 0 } } });
    expect(counts()).toEqual([null, "1 файл · 1 скилл · 0 хуков"]);
  });

  test("the plan's quick checks show the Home counts, the mode filter and the links", () => {
    const { socket } = renderPage();
    act(() => fireEvent.click(tab("install")));
    const checks = document.querySelector("#open-project-checks") as HTMLElement;
    expect(checks.querySelector(".ds-op-quick-head b")?.textContent).toBe("Предварительные проверки · 42/56");
    const modes = within(checks).getByRole("group", { name: "Режим проверки" });
    expect(modes.className).toBe("ds-filter");
    expect([...modes.querySelectorAll("button")].map((button) => [button.textContent, button.getAttribute("aria-pressed")])).toEqual([
      ["Офлайн", "true"],
      ["Онлайн", "false"],
    ]);
    act(() => fireEvent.click(within(modes).getByRole("button", { name: "Онлайн" })));
    expect(socket.sent.filter((body) => body.type === "home.snapshot").at(-1)).toMatchObject({ force: true, online: true });
    expect(within(modes).getByRole("button", { name: "Онлайн" }).getAttribute("aria-pressed")).toBe("true");
    const legend = [...checks.querySelectorAll("#open-project-health > span")].map((part) => [part.querySelector(".ds-dot")?.getAttribute("data-tone"), part.querySelector(".ds-sr")?.textContent, part.textContent?.replace(/^ · /, "").replace(/^\D+/, "").trim()]);
    expect(legend).toEqual([
      ["ok", "пройдено", "42"],
      ["warn", "внимание", "1"],
      ["err", "ошибки", "2"],
      ["idle", "не проверено", "11"],
    ]);
    expect(checks.querySelectorAll(".ds-op-bar span").length).toBe(4);
    expect(checks.querySelector('a[href="#/configuration"]')?.textContent).toBe("Настройки →");
    expect(checks.querySelector('a[href="#/diagnostics"]')?.textContent).toBe("Диагностика →");
  });

  test("cancelling the install dialog starts nothing; confirming starts one confirmed setup job", () => {
    const { socket } = renderPage();
    act(() => fireEvent.click(tab("install")));
    expect(screen.queryByText("Команды")).toBeNull();
    expect(document.querySelector("#open-project-install-command")?.textContent).toBe("harness update /work/project --capability engineering-suite");
    const install = document.querySelector("#open-project-install") as HTMLButtonElement;
    act(() => fireEvent.click(install));
    let dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("setup-update")).toBeTruthy();
    act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" })));
    expect(starts(socket)).toEqual([]);
    act(() => fireEvent.click(install));
    dialog = screen.getByRole("dialog");
    act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Запустить" })));
    expect(starts(socket)).toHaveLength(1);
    expect(starts(socket)[0]).toMatchObject({
      command_id: "setup-update",
      values: { capability: "engineering-suite" },
      confirmed: true,
    });
  });

  test("a blocked capability changes the plan and cannot be installed", () => {
    const { socket } = renderPage();
    act(() => fireEvent.click(tab("install")));
    act(() => fireEvent.click(screen.getByRole("radio", { name: /backend-orchestration/ })));
    expect(document.querySelector("#open-project-install-command")?.textContent).toBe(
      "harness update /work/project --capability backend-orchestration",
    );
    expect(document.querySelector("#open-project-blockers")?.textContent).toContain(".harness/orchestration/roles/developer.md");
    expect(document.querySelector("#open-project-plan .ds-op-foot")?.textContent).toContain("Разберите блокер перед установкой");
    const install = document.querySelector("#open-project-install") as HTMLButtonElement;
    expect(install.disabled).toBe(true);
    act(() => fireEvent.click(install));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(starts(socket)).toEqual([]);
  });

  test("a project that cannot be installed into shows the server's reason", () => {
    renderPage({ ...OPEN, target: null, error: "Не Git-проект" });
    expect(content()).toContain("Не Git-проект");
    expect(within(document.querySelector("#open-project-plan") as HTMLElement).getAllByText("Не Git-проект").length).toBeGreaterThan(0);
    expect((document.querySelector("#open-project-install") as HTMLButtonElement).disabled).toBe(true);
    expect(nodes()[0]).toEqual(["01 · Проект", "project", "Не Git-проект", "err"]);
    expect(document.querySelector("#open-project-stage")?.textContent).toBe("Этап внедрения: 1 из 5");
  });
});
