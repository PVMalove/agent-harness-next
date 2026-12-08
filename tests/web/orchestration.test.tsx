import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { lockLines } from "../../harness/console/frontend/src/orchestration/format";
import { BatchList, TicketList } from "../../harness/console/frontend/src/orchestration/OrchViews";
import type { OrchestrationSnapshot } from "../../harness/console/frontend/src/ws/ledger";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { CANCEL_REASON, FakeSocket, ManualClock, screenPage } from "./fake-socket";
import FACTS from "./fixtures/orch-snapshot-facts.json";
import ORCHESTRATION from "./fixtures/orch-snapshot.json";
import TIMELINE from "./fixtures/reports-timeline.json";

function renderOrchestration(language = "") {
  window.location.hash = `#/orchestration${language}`;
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
  const snapshot = socket.request("orchestration.snapshot");
  act(() => socket.reply(screenPage(snapshot.id, "orchestration.snapshot", JSON.stringify(ORCHESTRATION), { cached: true, age: 4 })));
  // The pending decisions live in the Gates tab: they are asked for when the tab opens.
  answerDecisions(socket);
  return socket;
}

function answerDecisions(socket: FakeSocket) {
  const asked = socket.sent.filter((body) => body.type === "decisions.snapshot").at(-1);
  if (asked) {
    act(() =>
      socket.reply({ v: 1, id: asked.id, type: "decisions.snapshot", ok: true, snapshot: { version: 1, items: [], total: 0, unavailable: false } }),
    );
  }
  const catalog = socket.sent.filter((body) => body.type === "job.catalog").at(-1);
  if (catalog) act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, commands: [], cancel_reason: CANCEL_REASON }));
}

function openBatch(socket: FakeSocket, batch: string) {
  act(() => fireEvent.click(document.querySelector(`#batch-history [data-batch="${batch}"]`) as HTMLElement));
  const request = socket.request("reports.timeline");
  expect(request).toMatchObject({ batch_id: batch });
  const page = screenPage(request.id, "reports.timeline", JSON.stringify(TIMELINE));
  delete page.cached;
  delete page.age_seconds;
  act(() => socket.reply(page));
}

const TUI_ONLY = new Set([
  "В работе (WIP)", "старейший 5 ч", "Ждёт подтверждения", "старейший —", "Заблокировано", "активные > 6 ч",
  "0 / 1  (0%)", "по тикетам", "Доработки", "повторные dispatch", "Batch по состояниям", "в работе 2 · завершён 1",
  "Возраст незавершённых", "< 1 дн 2 · 1–3 дн 0 · 3–7 дн 0 · > 7 дн 0", "PR по дням, 7 дней", "█        (1 0 0 0 0 0 0)",
  "Доработки по ролям", "developer 1", "developer 2 · qa 1 · review 1", "completed 3 · failed 1", "reported 4 · working 2",
  "missing 2 · found 1",
]);
const content = () => document.querySelector("main#content")?.textContent ?? "";
/** Opens a pipeline tab by its label (the marker number precedes it). */
const openTab = (name: string) =>
  act(() => fireEvent.click(within(document.querySelector("#orch-tabs") as HTMLElement).getByRole("tab", { name: new RegExp(`${name}$`) })));
const view = () => document.querySelector('main [role="tabpanel"]:not([hidden])') as HTMLElement;

describe("the Orchestration route", () => {
  beforeEach(() => FakeSocket.reset());

  test("shows every fact the TUI shows for the same snapshot and keeps the decisions", () => {
    const socket = renderOrchestration();
    expect(socket.request("orchestration.snapshot")).toMatchObject({ force: false });
    // The facts are spread over the mockup tabs: gather the page text of every tab.
    const tabs = document.querySelector("#orch-tabs") as HTMLElement;
    let shown = "";
    for (const tab of within(tabs).getAllByRole("tab")) {
      act(() => fireEvent.click(tab));
      answerDecisions(socket);
      shown += content();
    }
    // The TUI's KPI row and analytics text rows have no mockup slot: their figures are the mockup
    // KPI cards and the tab charts (parity-1066.md), so only their wording is not repeated.
    const tuiOnly = (fact: string) => TUI_ONLY.has(fact);
    expect((FACTS as string[]).filter((fact) => !shown.includes(fact) && !tuiOnly(fact))).toEqual([]);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Оркестрация");
    expect(screen.getByRole("heading", { name: "Ожидающие решения" })).toBeTruthy();
  });

  test("the QA lane follows the newest batch; the snapshot lists batches newest first", () => {
    renderOrchestration();
    expect(ORCHESTRATION.ledger.batches.map((batch) => batch.ticket)).toEqual(["#887", "#888", "#886"]);
    openTab("Качество");
    const lane = document.querySelector("#qa-lane") as HTMLElement;
    expect(within(lane).getByRole("heading").textContent).toBe("QA lane · #887");
    expect(lane.querySelectorAll(".qa-attempt")).toHaveLength(2);
  });

  test("a chosen batch opens its chronology and is carried to Recovery and Container route", () => {
    const socket = renderOrchestration();
    openTab("Runtime");
    expect(document.querySelector("#open-recovery")?.getAttribute("href")).toBe("#/recovery");
    openBatch(socket, "b-887");
    expect(content()).toContain("developer → review → qa → developer");
    expect(document.querySelector("#open-recovery")?.getAttribute("href")).toBe("#/recovery?batch=b-887");
    expect(document.querySelector("#open-container-route")?.getAttribute("href")).toBe("#/container-route?batch=b-887");
  });

  test("the state filter narrows the history; analytics tabs only switch the rows", () => {
    renderOrchestration();
    openTab("Runtime");
    const history = () => [...document.querySelectorAll("#batch-history [data-batch]")].map((row) => row.getAttribute("data-batch"));
    // Every batch of `batch list`, not only those the file ledger holds.
    expect(history()).toEqual(["b-887", "b-888", "b-886", "b-885"]);
    act(() => fireEvent.change(document.querySelector("#state-filter") as HTMLElement, { target: { value: "completed" } }));
    expect(history()).toEqual(["b-886"]);
  });

  test("the page is built on the design system: header actions on the right, summary, six pipe tabs and panels", () => {
    renderOrchestration();
    expect(document.querySelector(".ds-page.ds-fit[data-section=Orchestration]")).not.toBeNull();
    const actions = [...document.querySelectorAll(".ds-page-head .ds-head-actions > *")];
    expect(actions.map((item) => item.getAttribute("aria-label") ?? item.textContent?.trim())).toEqual(["Обновить", "Отчёты"]);
    expect(document.querySelectorAll("#orch-summary .ds-stat")).toHaveLength(4);
    expect(document.querySelector("#orch-summary #orch-mockup-kpis")?.textContent).toContain("QA с первого раза");
    // The pipe tabs, and «Все тикеты» / Batch / Dispatch of the pipeline panel (#1388).
    expect(document.querySelectorAll("main [role=tablist]")).toHaveLength(2);
    const labels = [...document.querySelectorAll("#orch-tabs .ds-pipe-label")].map((label) => label.textContent);
    expect(labels).toEqual(["Конвейер", "Поток", "Качество", "Runtime", "Контейнер", "Решения"]);
    expect(document.querySelector("main .orch-pill, main .orch-status")).toBeNull();
    const titles = () => [...view().querySelectorAll(".orch-chart h3, .panel h2, .ds-panel-title")].map((title) => title.textContent);
    expect(view().querySelector("#orch-stage-strip")).not.toBeNull();
    expect(view().querySelector("#orch-dispatch .ds-panel-body[data-scroll=list]")).not.toBeNull();
    openTab("Поток");
    expect(view().querySelector("#orch-scheme")).not.toBeNull();
    expect(view().querySelector(".orch-mini-flow")).not.toBeNull();
    expect(view().querySelector("#pipeline-stats")).not.toBeNull();
    openTab("Качество");
    expect(titles()).toEqual(expect.arrayContaining(["Evidence по стадиям", "Local QA attempts"]));
    expect(view().querySelector("#orch-qa-attempts")?.textContent).toContain("лог QA не найден");
    expect(view().querySelector("#qa-lane")).not.toBeNull();
    openTab("Runtime");
    expect(titles()).toContain("Recovery checks");
    expect(view().textContent).toContain("проверки восстановления в снимке не собираются");
    expect(view().querySelector("#ledger-lock")).not.toBeNull();
    expect(view().querySelector("#batch-history")).not.toBeNull();
    openTab("Решения");
    answerDecisions(FakeSocket.last);
    expect(within(view()).getByRole("heading", { name: "Ожидающие решения" })).toBeTruthy();
    expect(view().querySelector(".ds-legacy-island")).not.toBeNull();
  });

  test("the Container tab lists the ledger's dispatch containers with their states and a route link", () => {
    renderOrchestration();
    openTab("Контейнер");
    const rows = [...view().querySelectorAll("#orch-containers [data-container]")];
    expect(rows.map((row) => [row.getAttribute("data-container"), row.getAttribute("data-state")])).toEqual([
      ["d-qa", "stopped"],
      ["d-wip", "running"],
    ]);
    expect(view().querySelector('#orch-container-summary [data-state="running"]')?.textContent).toContain("Работает 1");
    expect(view().querySelector("#orch-containers .ds-panel-meta")?.textContent).toBe("состояние по ledger");
    act(() => fireEvent.click(rows[1]!));
    expect(view().querySelector("#orch-container-detail .ds-panel-title")?.textContent).toBe("d-wip");
    expect(view().querySelector("#orch-container-route")?.getAttribute("href")).toBe("#/container-route?batch=b-887");
  });

  test("without containers in the snapshot the Container tab explains that there are none", () => {
    FakeSocket.reset();
    window.location.hash = "#/orchestration";
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: new ManualClock(), probeHealth: async () => false });
    render(
      <LanguageProvider>
        <App client={client} />
      </LanguageProvider>,
    );
    const socket = FakeSocket.last;
    act(() => socket.open());
    const { containers: _containers, ...older } = ORCHESTRATION;
    const request = socket.request("orchestration.snapshot");
    act(() => socket.reply(screenPage(request.id, "orchestration.snapshot", JSON.stringify(older))));
    openTab("Контейнер");
    // An older server says nothing about containers: unknown, not "none" (review of PR #1186).
    expect(view().querySelector("#orch-containers-empty")?.textContent).toBe(
      "Контейнеры неизвестны: этот сервер не сообщает о контейнерах dispatch",
    );
    expect(view().querySelector("[data-container]")).toBeNull();
  });

  test("the Flow tab draws the compact grouped pipeline: 11 nodes, 13 edges, 3 groups in 1200×270", () => {
    renderOrchestration();
    openTab("Поток");
    const map = document.querySelector("#orch-scheme") as HTMLElement;
    expect(map.querySelector("svg.orch-map")?.getAttribute("viewBox")).toBe("0 0 1200 270");
    expect(map.querySelectorAll("[data-node]")).toHaveLength(11);
    expect(map.querySelectorAll("path.orch-map-edge")).toHaveLength(13);
    expect([...map.querySelectorAll("rect.orch-map-bg")].every((rect) => rect.getAttribute("height") === "42")).toBe(true);
    expect(map.querySelectorAll(".orch-group")).toHaveLength(3);
    // The live step of each active batch: #888's architect is at work, #887's QA reported and
    // waits for the coordinator's QA gate; #887's older developer stage is open but not live.
    const node = (name: string) => map.querySelector(`[data-node="${name}"]`) as Element;
    expect(node("Архитектор").getAttribute("class")).toContain("active");
    expect(node("Approve QA").getAttribute("class")).toContain("live");
    expect(node("Разработчик").getAttribute("class")).not.toContain("active");
    expect(node("Разработчик").querySelector(".orch-map-count text")?.textContent).toBe("1");
    expect(map.querySelectorAll(".orch-map-edge.active")).toHaveLength(2);
    expect(map.querySelector("#orch-map-facts .orch-live")?.textContent).toBe("живой шаг: #887 · Approve QA; #888 · Architect");
    // The task filter narrows the map and its figures to one ticket (#1388).
    const filter = within(map).getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.value)).toEqual(["", "#888", "#887", "#886"]);
    act(() => fireEvent.change(filter, { target: { value: "#888" } }));
    expect(map.querySelector("#orch-map-facts .orch-live")?.textContent).toBe("живой шаг: #888 · Architect");
    expect(node("Approve QA").getAttribute("class")).not.toContain("live");
    expect(node("Разработчик").querySelector(".orch-map-count text")?.textContent).toBe("0");
    act(() => fireEvent.change(filter, { target: { value: "" } }));
    const flow = document.querySelector('#orch-tab-view[data-tab="flow"]') as HTMLElement;
    expect([...flow.querySelectorAll(".orch-chart h3")].map((h) => h.textContent)).toContain("Время цикла p50 / p95");
    expect(flow.textContent).toContain("Developer");
    expect(flow.textContent).not.toMatch(/\bcompleted\b/);
    openTab("Качество");
    expect(document.querySelector('#orch-tab-view[data-tab="quality"]')?.textContent).toContain("QA с первого раза");
    // A batch card and a ticket row never print a title placeholder.
    openTab("Конвейер");
    expect(content()).not.toContain("название: нет данных");
  });

  test("the Decisions tab draws the kernel's hourly latency trend of the last day", () => {
    renderOrchestration();
    const gates = ORCHESTRATION.analytics.gates.latency_p50_by_hour;
    expect(gates).toHaveLength(24);
    expect(gates[23]).toBe(600);
    openTab("Решения");
    const trend = document.querySelector("#orch-gate-trend") as HTMLElement;
    expect(trend.querySelector("h3")?.textContent).toBe("Тренд latency за сутки");
    // One hour with a decision: a dot per series, no line, no no-data state.
    expect(trend.querySelectorAll("circle.orch-line-avg-dot, circle.orch-line-p95-dot")).toHaveLength(2);
    expect(trend.querySelector(".no-data")).toBeNull();
    expect(document.querySelector("#orch-tab-view")?.textContent).not.toContain("нет данных");
  });

  test("the lock panel words a free, an unreadable and a held lock as the TUI does", () => {
    expect(lockLines({ locked: false }, null, "ru")).toEqual(["Lock ledger свободен."]);
    expect(lockLines(null, "boom", "en")).toEqual(["Ledger lock: state unavailable: boom"]);
    expect(lockLines({ locked: false, qa_lease: null }, null, "en")).toEqual(["The ledger lock is free.", "The QA lease is free."]);
    expect(lockLines({ ...ORCHESTRATION.lock.lock, release_available: true }, null, "ru")[2]).toBe(
      "Держится: 1 мин 15 с · до снятия по таймауту: доступно",
    );
  });

  test("English labels come from the catalog", () => {
    renderOrchestration("?lang=en");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Orchestration");
    openTab("Runtime");
    expect(content()).toContain("Ledger lock held: report submit");
    expect(content()).toContain("Pipeline state, batch history and human decisions.");
    expect(content()).toContain("in progress (2)");
  });

  test("the Pipeline tab: a card per batch of the history, five-column dispatch rows, the scope and the all-tickets table", () => {
    renderOrchestration();
    const cards = [...document.querySelectorAll(".orch-batches > article.orch-batch")];
    // Every batch `batch list` reports, more than the three of the old mockup limit.
    expect(cards.map((card) => card.getAttribute("data-batch"))).toEqual(ORCHESTRATION.history.batches.map((batch) => batch.batch_id));
    expect(cards).toHaveLength(4);
    expect(cards.map((card) => card.className.split(" ").at(-1))).toEqual(["awaiting", "working", "done", "done"]);
    expect(cards[0]!.querySelector("h3")?.textContent).toBe("#887 · feature/issue-887");
    expect(cards[0]!.querySelector(".orch-batch-meta")?.textContent).toContain("QA");
    // The coordinator's progress: a segment per role with its status, never recomputed here.
    const segments = [...cards[0]!.querySelectorAll(".orch-mini .orch-mini-step")];
    expect(segments.map((step) => step.className.replace("orch-mini-step", "").trim())).toEqual(["done", "current", "", "", ""]);
    expect(segments.map((step) => step.getAttribute("data-status"))).toEqual(["done", "running", "waiting", "waiting", "waiting"]);
    expect(segments[1]!.getAttribute("title")).toBe("developer · выполняется · попытки: 2");
    expect(cards[3]!.querySelectorAll(".orch-mini .orch-mini-step")).toHaveLength(3);
    expect(cards[0]!.querySelector('h3 a[href="#/agent-activity?batch=b-887"]')).not.toBeNull();
    expect(cards[0]!.querySelector('.orch-batch-foot a[href="#/agent-activity?batch=b-887"]')).not.toBeNull();
    expect(cards[0]!.querySelector('.orch-batch-foot a[href="#/recovery?batch=b-887"]')).not.toBeNull();
    expect(cards[0]!.querySelector('.orch-batch-foot a[href="#/container-route?batch=b-887"]')).not.toBeNull();
    expect(cards[0]!.querySelector(".orch-batch-head .ds-status")).not.toBeNull();
    // «Все тикеты», «Batch» and «Dispatch» are tabs of one panel with one scroll (#1388); the tickets open first.
    const queueTab = (name: string) => act(() => fireEvent.click(within(document.querySelector("#orch-queue-tabs") as HTMLElement).getByRole("tab", { name })));
    expect([...document.querySelectorAll("#orch-queue-tabs [role=tab]")].map((tab) => tab.textContent)).toEqual(["Все тикеты", "Batch", "Dispatch"]);
    expect(document.querySelector("#orch-dispatch-list")).toBeNull();
    const table = document.querySelector("#orch-tickets .orch-ticket-table") as HTMLElement;
    expect([...table.querySelectorAll(".orch-ticket-head span")].map((cell) => cell.textContent)).toEqual(["тикет", "название", "стадия / роль", "статус", "возраст", "обновлён"]);
    expect(table.querySelectorAll(".orch-ticket-row")).toHaveLength(3);
    expect(document.querySelector("#orch-dispatch .orch-tickets-count")?.textContent).toBe("3 в выборке");
    queueTab("Dispatch");
    expect(document.querySelector("#orch-tickets")).toBeNull();
    const rows = [...document.querySelectorAll("#orch-dispatch-list .orch-dispatch-row")];
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      expect(row.classList.contains("row")).toBe(false);
      expect([...row.children].map((child) => child.className.split(" ")[0])).toEqual(["orch-role", "orch-dispatch-main", "orch-state", "orch-heartbeat", "orch-link"]);
      expect(row.querySelector(".orch-state .ds-status")).not.toBeNull();
      expect(row.querySelector(".orch-dispatch-main small")?.textContent).not.toMatch(/T\d{2}:\d{2}/);
    }
    // «Batch» lists every batch of the ledger, newest first, with its dispatches and a Recovery link.
    queueTab("Batch");
    const batchRows = [...document.querySelectorAll("#orch-batch-list .orch-ticket-row")];
    expect(batchRows.map((row) => row.getAttribute("data-batch"))).toHaveLength(ORCHESTRATION.ledger.batches.length);
    expect(batchRows[0]!.querySelector(".orch-state")?.getAttribute("href")).toMatch(/^#\/recovery\?batch=/);
    expect(document.querySelector("#orch-dispatch .orch-dispatch-filters")).toBeNull();
    // «Активные» keeps the working and blocked dispatches only.
    queueTab("Dispatch");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Активные" })));
    const active = [...document.querySelectorAll("#orch-dispatch-list .orch-dispatch-row")].map((row) => row.getAttribute("data-dispatch"));
    expect(active.sort()).toEqual(["d-arch-888", "d-wip"]);
    expect(document.querySelector("#orch-tickets")).toBeNull();
  });
});

describe("the All tickets table", () => {
  test("a ticket with several batches shows its newest batch", () => {
    const base = ORCHESTRATION.ledger.batches[0];
    const data = {
      ...ORCHESTRATION,
      ledger: {
        ...ORCHESTRATION.ledger,
        batches: [
          { ...base, batch_id: "b-old", branch: "feature/old", created_at: "2026-11-01T08:00:00+00:00", state: "failed", ticket: "#900" },
          { ...base, batch_id: "b-new", branch: "feature/new", created_at: "2026-11-08T08:00:00+00:00", state: "active", ticket: "#900" },
        ],
        stages: [],
      },
    } as unknown as OrchestrationSnapshot;
    render(
      <LanguageProvider>
        <TicketList data={data} now={Date.parse("2026-11-08T10:00:00+00:00")} />
      </LanguageProvider>,
    );
    const rows = [...document.querySelectorAll("#orch-tickets .orch-ticket-row")];
    expect(rows.map((row) => row.getAttribute("data-batch"))).toEqual(["b-new"]);
  });
});

describe("the Batch table", () => {
  test("a batch shows how long it ran: an active one until now, a closed one until its last record", () => {
    render(
      <LanguageProvider>
        <BatchList data={ORCHESTRATION as unknown as OrchestrationSnapshot} now={Date.parse("2026-11-08T12:30:00+00:00")} />
      </LanguageProvider>,
    );
    const head = [...document.querySelectorAll("#orch-batch-list .orch-ticket-head span")].map((cell) => cell.textContent);
    expect(head).toEqual(["batch", "ветка", "dispatch", "статус", "длительность", "старт"]);
    const ran = (batch: string) => document.querySelector(`#orch-batch-list [data-batch="${batch}"] .orch-batch-ran`)?.textContent;
    // b-887 is active since 09:00; b-886 completed when its PR opened, 2026-11-02 10:30.
    expect(ran("b-887")).toBe("3 ч 30 мин");
    expect(ran("b-886")).toBe("1 дн 2 ч");
    // Dispatch is a row of role icons, oldest first, named for assistive technology; no number.
    const icons = document.querySelector('#orch-batch-list [data-batch="b-887"] .orch-batch-dispatches') as HTMLElement;
    expect(icons.querySelectorAll(".orch-role")).toHaveLength(4);
    expect(icons.textContent).toBe("");
  });
});
