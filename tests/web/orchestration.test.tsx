import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { lockLines } from "../../harness/console/frontend/src/orchestration/format";
import { QueueIsland } from "../../harness/console/frontend/src/orchestration/PipelineTab";
import { bugfixSegments } from "../../harness/console/frontend/src/orchestration/progress";
import type { OrchestrationSnapshot } from "../../harness/console/frontend/src/ws/ledger";
import { CANCEL_REASON, FakeSocket, screenPage } from "./fake-socket";
import { createAnswerTracker, renderAppRoute } from "./render-route";
import ROUTE from "./fixtures/container-route.json";
import FACTS from "./fixtures/orch-snapshot-facts.json";
import ORCHESTRATION from "./fixtures/orch-snapshot.json";
import RECOVERY from "./fixtures/recovery.json";

function renderOrchestration(language = "", snapshot: unknown = ORCHESTRATION) {
  const { socket } = renderAppRoute(`#/orchestration${language}`);
  const request = socket.request("orchestration.snapshot");
  act(() => socket.reply(screenPage(request.id, "orchestration.snapshot", JSON.stringify(snapshot), { cached: true, age: 4 })));
  answerDecisions(socket);
  return socket;
}

const unanswered = createAnswerTracker();

/** Answers the pending decisions and the command catalog the page and the Decisions tab ask for. */
function answerDecisions(socket: FakeSocket) {
  for (const asked of socket.sent.filter((body) => body.type === "decisions.snapshot" && unanswered(socket, body.id))) {
    act(() => socket.reply({ v: 1, id: asked.id, type: "decisions.snapshot", ok: true, snapshot: { version: 1, items: [], total: 0, unavailable: false } }));
  }
  const catalog = socket.sent.filter((body) => body.type === "job.catalog").at(-1);
  if (catalog && unanswered(socket, catalog.id)) {
    act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, commands: [], cancel_reason: CANCEL_REASON }));
  }
}

function answer(socket: FakeSocket, type: string, value: unknown) {
  const request = socket.request(type);
  act(() => socket.reply(screenPage(request.id, type, JSON.stringify(value), { cached: true, age: 1 })));
  return request;
}

/* The TUI's KPI row, its analytics text rows, the pipeline-stats block and the history select
   labels have no slot in the v4 mockup: their figures are the KPI strips and the tab islands
   (Batch/Dispatch counts, stage_states, cycle and aging, PR states, the history table), so only the
   TUI's wording of them is not repeated on the page. */
const TUI_ONLY = new Set([
  // KPI row and analytics rows (tui/stats.py kpi_tiles, analytics_rows).
  "В работе (WIP)", "Ждёт подтверждения", "старейший —", "Заблокировано", "Без движения", "активные > 6 ч",
  "0 / 1  (0%)", "по тикетам", "Доработки", "повторные dispatch", "Цикл до PR", "PR за 7 дней", "Batch по состояниям",
  "в работе 2 · завершён 1", "Возраст незавершённых", "< 1 дн 2 · 1–3 дн 0 · 3–7 дн 0 · > 7 дн 0", "PR по дням, 7 дней",
  "█        (1 0 0 0 0 0 0)", "Цикл до PR p50 / p95", "Доработки по ролям", "developer 1", "Отчёты по ролям",
  "developer 2 · qa 1 · review 1", "Итоги отчётов", "completed 3 · failed 1", "Неудачные попытки QA", "reported 4 · working 2",
  "Старейшая не завершённая", "Ждут подтверждения", "Ожидание p50 / p95", "— / —", "Старейшее ожидание", "PR по состояниям",
  "missing 2 · found 1",
  // Pipeline statistics (tui/stats.py pipeline_stats_fields).
  "Запусков (batch)", "3, тикетов: 3", "По состояниям", "в работе 2, завершён 1", "Dispatch по ролям",
  "architect 1, developer 3, qa 1, review 1", "Отчёты по итогам", "завершено 3, провалено 1", "QA-прогонов",
  "1, неудачных попыток qa-lane: 1", "Период", "01.11.2026 08:00 UTC — 08.11.2026 09:00 UTC",
  // History select labels (tui/stats.py batch_label).
  "#887 · в работе · 08.11.2026 09:00 UTC", "#888 · в работе · 08.11.2026 08:00 UTC",
  "#886 · завершён · 01.11.2026 08:00 UTC", "#885 · отменён · 30.10.2026 08:00 UTC",
  "#889 · в работе · 29.10.2026 08:00 UTC",
]);
const content = () => document.querySelector("main#content")?.textContent ?? "";
const openTab = (name: string) =>
  act(() => fireEvent.click(within(document.querySelector("#orch-tabs") as HTMLElement).getByRole("tab", { name: new RegExp(name) })));
const view = () => document.querySelector('main [role="tabpanel"][id^="orch-tab-"]:not([hidden])') as HTMLElement;

describe("the Orchestration route", () => {
  beforeEach(() => FakeSocket.reset());

  test("shows every fact the TUI shows for the same snapshot, except the TUI-only wording", () => {
    const socket = renderOrchestration();
    expect(socket.request("orchestration.snapshot")).toMatchObject({ force: false });
    let shown = "";
    for (const tab of within(document.querySelector("#orch-tabs") as HTMLElement).getAllByRole("tab")) {
      act(() => fireEvent.click(tab));
      answerDecisions(socket);
      shown += content();
    }
    expect((FACTS as string[]).filter((fact) => !shown.includes(fact) && !TUI_ONLY.has(fact))).toEqual([]);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Оркестрация");
  });

  test("the page: header actions, the KPI strip and five pill tabs", () => {
    renderOrchestration();
    expect(document.querySelector(".ds-page.ds-fit.ds-orch[data-section=Orchestration]")).not.toBeNull();
    const actions = [...document.querySelectorAll(".ds-page-head .ds-head-actions > *")].map((item) => item.id);
    expect(actions).toEqual(["orch-cache", "orch-refresh"]);
    expect(document.querySelector("#orch-cache")?.textContent).toBe("Снимок 4 с назад");
    const cards = [...document.querySelectorAll("#orch-summary .ds-orch-kpi")];
    expect(cards.map((card) => card.querySelector(".ds-orch-kpi-top")?.textContent?.trim())).toEqual([
      expect.stringContaining("Batch в конвейере"),
      expect.stringContaining("Dispatch назначено"),
      "Активные",
      "Решения и recovery",
    ]);
    // The ledger holds three batches, two of them active; two dispatches are at work.
    expect(cards[0]!.querySelector(".ds-orch-kpi-value")?.textContent).toBe("3");
    expect(cards[2]!.querySelector(".ds-orch-kpi-value")?.textContent).toBe("2");
    const labels = [...document.querySelectorAll("#orch-tabs .ds-pipe-label")].map((label) => label.textContent);
    expect(labels).toEqual(["Конвейер", "Поток и качество", "Runtime", "Контейнеры и маршрут", "Решения и recovery", "Логи"]);
    const badges = [...document.querySelectorAll("#orch-tabs .ds-pipe-badge")].map((badge) => badge.textContent);
    expect(badges).toEqual(["2", "0"]);
    // No legacy orchestration class is left on the page.
    expect(document.querySelector('main [class*="orch-"]:not([class*="ds-orch"])')).toBeNull();
  });

  test("«Обновить» asks for a fresh snapshot", () => {
    const socket = renderOrchestration();
    act(() => fireEvent.click(document.querySelector("#orch-refresh") as HTMLElement));
    expect(socket.request("orchestration.snapshot")).toMatchObject({ force: true });
  });

  test("the Pipeline tab: the role strip, the queue tabs and a card per batch of the history", () => {
    renderOrchestration();
    const roles = [...document.querySelectorAll("#orch-stage-strip [data-role]")];
    expect(roles.map((role) => [role.getAttribute("data-role"), role.querySelector(".ds-orch-role-count")?.textContent])).toEqual([
      ["architect", "1 активн."],
      ["developer", "1 активн."],
      ["review", "0 активн."],
      ["qa", "0 активн."],
    ]);
    const queue = document.querySelector("#orch-dispatch") as HTMLElement;
    expect([...queue.querySelectorAll("#orch-queue-tabs [role=tab]")].map((tab) => tab.textContent)).toEqual(["1Все тикеты", "2Batch", "3Dispatch"]);
    expect([...queue.querySelectorAll("#orch-tickets tr[data-batch]")].map((row) => row.getAttribute("data-batch"))).toEqual(["b-887", "b-888", "b-886"]);
    expect(queue.querySelector("#orch-queue-count")?.textContent).toBe("3 в выборке");
    expect(queue.querySelector("#orch-tickets")?.getAttribute("data-scroll")).toBe("list");

    const cards = [...document.querySelectorAll("#orch-batch-cards article.ds-orch-card")];
    expect(cards.map((card) => card.getAttribute("data-batch"))).toEqual(ORCHESTRATION.history.batches.map((batch) => batch.batch_id));
    expect(cards[0]!.classList.contains("ds-orch-on")).toBe(true);
    expect(cards[0]!.querySelector("h3")?.textContent).toBe("#887 · feature/issue-887");
    // The coordinator's progress: a segment per role with its status, never recomputed here.
    const segments = [...cards[0]!.querySelectorAll(".ds-orch-segs > span")];
    expect(segments.map((segment) => segment.getAttribute("data-status"))).toEqual(["done", "running", "waiting", "waiting", "waiting"]);
    expect(segments.map((segment) => segment.className)).toEqual([
      "ds-orch-seg ds-orch-seg-done",
      "ds-orch-seg ds-orch-seg-live",
      "ds-orch-seg",
      "ds-orch-seg",
      "ds-orch-seg",
    ]);
    expect(segments[1]!.getAttribute("title")).toBe("developer · выполняется · попытки: 2");
    expect(cards[0]!.querySelector('a[href="#/agent-activity?batch=b-887"]')).not.toBeNull();
    // Choosing a batch in the queue marks its card.
    act(() => fireEvent.click(within(queue.querySelector('#orch-tickets [data-batch="b-888"]') as HTMLElement).getByRole("button")));
    expect(document.querySelector('#orch-batch-cards [data-batch="b-888"]')?.classList.contains("ds-orch-on")).toBe(true);
    expect(document.querySelector('#orch-batch-cards [data-batch="b-887"]')?.classList.contains("ds-orch-on")).toBe(false);
  });

  test("the Dispatch view filters by scope and role; the Batch view lists every ledger batch", () => {
    renderOrchestration();
    const queueTab = (name: string) =>
      act(() => fireEvent.click(within(document.querySelector("#orch-queue-tabs") as HTMLElement).getByRole("tab", { name: new RegExp(name) })));
    queueTab("Batch");
    expect([...document.querySelectorAll("#orch-batch-list tr[data-batch]")].map((row) => row.getAttribute("data-batch"))).toEqual(["b-887", "b-888", "b-886"]);
    queueTab("Dispatch");
    expect(document.querySelector("#orch-tickets")).toBeNull();
    const rows = () => [...document.querySelectorAll("#orch-dispatch-list tr[data-dispatch]")].map((row) => row.getAttribute("data-dispatch"));
    expect(rows()).toHaveLength(ORCHESTRATION.ledger.stages.length);
    const scope = screen.getByRole("combobox", { name: "Охват" });
    expect([...(scope as HTMLSelectElement).options].map((option) => option.textContent)).toEqual(["Все (6)", "Активные (2)"]);
    act(() => fireEvent.change(scope, { target: { value: "active" } }));
    expect(rows().sort()).toEqual(["d-arch-888", "d-wip"]);
    act(() => fireEvent.change(screen.getByRole("combobox", { name: "Роль dispatch" }), { target: { value: "developer" } }));
    expect(rows()).toEqual(["d-wip"]);
    expect(document.querySelector('#orch-dispatch-list [data-dispatch="d-wip"] a')?.getAttribute("href")).toBe("#/agent-activity?batch=b-887");
  });

  test("a bugfix batch card shows its kind, target and stages; an ordinary card stays as it was", () => {
    renderOrchestration();
    const card = document.querySelector('#orch-batch-cards [data-batch="b-889"]') as HTMLElement;
    expect(card.querySelector("[data-bugfix]")?.textContent).toBe("hotfix");
    expect(card.querySelector("[data-bugfix-target]")?.textContent).toBe("release/1.4");
    const segments = [...card.querySelectorAll(".ds-orch-segs > span")];
    expect(segments.map((segment) => segment.getAttribute("data-stage"))).toEqual(ORCHESTRATION.bugfix.batches[0]!.stages);
    expect(segments.map((segment) => segment.getAttribute("data-status"))).toEqual([...Array(7).fill("done"), "running"]);
    expect(segments.at(-1)!.getAttribute("title")).toBe("release gate · выполняется");
    const ordinary = document.querySelector('#orch-batch-cards [data-batch="b-887"]') as HTMLElement;
    expect(ordinary.querySelector("[data-bugfix]")).toBeNull();
    expect(ordinary.querySelector("[data-stage]")).toBeNull();
    expect([...ordinary.querySelectorAll(".ds-orch-segs > span")].map((segment) => segment.getAttribute("data-status"))).toEqual(["done", "running", "waiting", "waiting", "waiting"]);
  });

  test("bugfix stage segments follow the batch state: a closed or stopped batch never looks finished", () => {
    const view = { stage: "qa", stages: ["diagnose", "developer", "qa", "publish"] };
    const statuses = (state: string) => bugfixSegments(view, state).map((segment) => segment.status);
    expect(statuses("active")).toEqual(["done", "done", "running", "waiting"]);
    expect(statuses("completed")).toEqual(["done", "done", "done", "done"]);
    expect(statuses("abandoned")).toEqual(["done", "done", "cancelled", "cancelled"]);
    expect(statuses("not-required")).toEqual(["done", "done", "cancelled", "cancelled"]);
    expect(statuses("blocked")).toEqual(["done", "done", "blocked", "waiting"]);
    expect(statuses("failed")).toEqual(["done", "done", "blocked", "waiting"]);
  });

  test("the Decisions tab shows the stage, red test, pair selection and release gate of a bugfix batch only", () => {
    const socket = renderOrchestration();
    act(() => fireEvent.click(within(document.querySelector('#orch-batch-cards [data-batch="b-889"]') as HTMLElement).getByRole("button", { name: "Recovery" })));
    expect(view().id).toBe("orch-tab-gates");
    answer(socket, "recovery.view", RECOVERY);
    const block = view().querySelector("#orch-bugfix") as HTMLElement;
    const text = block.textContent ?? "";
    for (const fact of ["hotfix", "release/1.4", "release gate", "ticket-impact", "красный", "зелёный", "пара записана"]) {
      expect(text).toContain(fact);
    }
    act(() => fireEvent.click(view().querySelector('#recovery-view [data-batch="b-887"]') as HTMLElement));
    expect(view().querySelector("#orch-bugfix")).toBeNull();
  });

  test("the ticket queue names the bugfix stage of a bugfix batch", () => {
    const parsed = ORCHESTRATION as unknown as OrchestrationSnapshot;
    const bugfix = { ...parsed.bugfix.batches[0]!, batch_id: "b-888", stage: "confirm-cause" };
    const data = { ...parsed, bugfix: { batches: [bugfix], unavailable: "" } };
    render(
      <LanguageProvider>
        <QueueIsland data={data} selected="" onSelect={() => undefined} now={Date.parse("2026-11-08T10:00:00+00:00")} />
      </LanguageProvider>,
    );
    const stage = (batch: string) => document.querySelector(`#orch-tickets tr[data-batch="${batch}"]`)!.children[2]!.textContent;
    expect(stage("b-888")).toBe("подтверждение причины");
    expect(stage("b-887")).not.toContain("подтверждение причины");
  });

  test("a batch card opens its containers and its recovery on the other tabs", () => {
    const socket = renderOrchestration();
    const card = document.querySelector('#orch-batch-cards [data-batch="b-888"]') as HTMLElement;
    act(() => fireEvent.click(within(card).getByRole("button", { name: "Контейнеры" })));
    expect(view().id).toBe("orch-tab-containers");
    expect(socket.request("container_route.view")).toMatchObject({ batch: "b-888" });
    openTab("Конвейер");
    act(() => fireEvent.click(within(document.querySelector('#orch-batch-cards [data-batch="b-886"]') as HTMLElement).getByRole("button", { name: "Recovery" })));
    expect(view().id).toBe("orch-tab-gates");
    expect(socket.request("recovery.view")).toMatchObject({ batch: "b-886", skip: [] });
    expect(document.querySelector('#recovery-view [data-batch="b-886"]')?.getAttribute("aria-pressed")).toBe("true");
  });

  test("the Flow tab draws the mockup's scheme: 13 nodes, the live steps and the task filter", () => {
    renderOrchestration();
    openTab("Поток");
    const map = document.querySelector("#orch-scheme") as HTMLElement;
    expect(map.querySelector("svg")?.getAttribute("viewBox")).toBe("0 0 1280 278");
    expect(map.querySelectorAll("[data-node]")).toHaveLength(13);
    const node = (id: string) => map.querySelector(`[data-node="${id}"]`) as Element;
    // #888's architect is at work; #887's QA reported and waits for the coordinator's QA gate.
    expect(node("arch").getAttribute("class")).toContain("ds-orch-node-live");
    expect(node("approve_qa").getAttribute("class")).toBe("ds-orch-node ds-orch-node-live ds-orch-node-gate");
    expect(map.querySelector("#orch-map-facts")?.textContent).toBe("живой шаг: #887 · Approve QA; #888 · Architect");
    // The selected node is described in the inspector; Enter selects a node from the keyboard.
    expect(map.querySelector("#orch-node-inspector b")?.textContent).toBe("Разработчик");
    act(() => fireEvent.keyDown(node("qa"), { key: "Enter" }));
    expect(node("qa").getAttribute("aria-pressed")).toBe("true");
    expect(map.querySelector("#orch-node-inspector b")?.textContent).toBe("QA · clean-room");
    const filter = within(map).getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.value)).toEqual(["", "#887", "#888"]);
    act(() => fireEvent.change(filter, { target: { value: "#888" } }));
    expect(node("approve_qa").getAttribute("class")).toBe("ds-orch-node ds-orch-node-gate");
    expect(node("arch").getAttribute("class")).toContain("ds-orch-node-live");
    // The telemetry islands and the evidence matrix.
    expect(view().querySelector("#orch-cycle")).not.toBeNull();
    expect(view().querySelector("#orch-aging")).not.toBeNull();
    expect(view().querySelectorAll("#orch-evidence [data-batch]").length).toBeGreaterThan(0);
    expect(view().querySelector("#orch-qa-attempts")).not.toBeNull();
  });

  test("the Runtime tab: the lock, the state filter of the history and links to the other tabs", () => {
    renderOrchestration();
    openTab("Runtime");
    expect(view().querySelectorAll("#orch-runtime-kpis .ds-orch-kpi")).toHaveLength(4);
    expect(view().querySelector("#ledger-lock")?.textContent).toContain("Lock ledger занят: report submit");
    const history = () => [...document.querySelectorAll("#batch-history [data-batch]")].map((row) => row.getAttribute("data-batch"));
    // Every batch of `batch list`, not only those the file ledger holds.
    expect(history()).toEqual(["b-887", "b-888", "b-886", "b-885", "b-889"]);
    act(() => fireEvent.change(document.querySelector("#state-filter") as HTMLElement, { target: { value: "completed" } }));
    expect(history()).toEqual(["b-886"]);
    act(() => fireEvent.click(document.querySelector("#open-container-route") as HTMLElement));
    expect(view().id).toBe("orch-tab-containers");
    openTab("Runtime");
    act(() => fireEvent.click(document.querySelector("#open-recovery") as HTMLElement));
    expect(view().id).toBe("orch-tab-gates");
  });

  test("the Containers tab lists the ledger's containers and the container route of the batch", () => {
    const socket = renderOrchestration();
    openTab("Контейнеры");
    const rows = [...view().querySelectorAll("#orch-containers [data-container]")];
    expect(rows.map((row) => [row.getAttribute("data-container"), row.getAttribute("data-state")])).toEqual([
      ["d-qa", "stopped"],
      ["d-wip", "running"],
    ]);
    // The route of the selected batch for its worker's role.
    const request = answer(socket, "container_route.view", ROUTE);
    expect(request).toMatchObject({ batch: "b-887", role: "developer", runtime: "" });
    const steps = within(document.querySelector("#orch-route-tabs") as HTMLElement).getAllByRole("tab");
    expect(steps).toHaveLength(6);
    expect(document.querySelector("#orch-route-panel")?.getAttribute("role")).toBe("tabpanel");
    act(() => fireEvent.click(steps[5]!));
    expect(document.querySelector("#orch-route-panel")?.getAttribute("data-stage")).toBe("cleanup");
    // Only the recheck runs here: the changing container commands stay in the local TUI.
    const cleanup = [...document.querySelectorAll("#view-actions [data-action] button")];
    expect(cleanup.length).toBeGreaterThan(0);
    expect(cleanup.every((button) => button.getAttribute("aria-disabled") === "true" || (button as HTMLButtonElement).disabled)).toBe(true);
    act(() => fireEvent.click(steps[1]!));
    const recheck = within(document.querySelector('#view-actions [data-action="recheck"]') as HTMLElement).getByRole("button");
    act(() => fireEvent.click(recheck));
    expect(socket.sent.filter((body) => body.type === "container_route.view")).toHaveLength(2);
    // Clicking a QA container explicitly previews the container route for role `qa`.
    act(() => fireEvent.click(within(rows[0] as HTMLElement).getByRole("button")));
    const qaRoute = answer(socket, "container_route.view", ROUTE);
    expect(qaRoute).toMatchObject({ batch: "b-887", role: "qa", runtime: "" });
    expect(socket.sent.filter((body) => body.type === "job.start")).toEqual([]);
  });

  test("without containers in the snapshot the Containers tab explains that they are unknown", () => {
    const { containers: _containers, ...older } = ORCHESTRATION;
    renderOrchestration("", older);
    openTab("Контейнеры");
    // An older server says nothing about containers: unknown, not "none" (review of PR #1186).
    expect(view().querySelector("#orch-containers-empty")?.textContent).toBe(
      "Контейнеры неизвестны: этот сервер не сообщает о контейнерах dispatch",
    );
    expect(view().querySelector("[data-container]")).toBeNull();
  });

  test("the Decisions tab keeps the human decisions and opens the recovery of the chosen batch", () => {
    const socket = renderOrchestration();
    openTab("Решения");
    answerDecisions(socket);
    expect(within(view()).getByRole("heading", { name: "Ожидающие решения" })).toBeTruthy();
    expect(view().querySelector("#orch-gates .ds-legacy-island")).not.toBeNull();
    const request = answer(socket, "recovery.view", RECOVERY);
    expect(request).toMatchObject({ batch: "b-887", skip: [] });
    const actions = [...view().querySelectorAll("#recovery-actions [data-action]")].map((item) => item.getAttribute("data-action"));
    // The advisory «skip» stays on the hidden #/recovery route.
    expect(actions).not.toContain("skip");
    expect(actions).toContain("resume");
    expect(view().querySelectorAll("#recovery-checks [data-state]").length).toBeGreaterThan(0);
    // A disabled action explains itself and starts nothing.
    act(() => fireEvent.click(within(view().querySelector('#recovery-actions [data-action="resume"]') as HTMLElement).getByRole("button")));
    expect(view().querySelector("#recovery-status")?.textContent).toContain("ядро: проверка не пройдена");
    expect(socket.sent.filter((body) => body.type === "job.start")).toHaveLength(0);
    act(() => fireEvent.click(view().querySelector('#recovery-view [data-batch="b-888"]') as HTMLElement));
    expect(socket.request("recovery.view")).toMatchObject({ batch: "b-888" });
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
    expect(content()).toContain("Pipeline state, live flow and quality, runtime, container route, decisions, and recovery.");
    expect([...document.querySelectorAll("#orch-tabs .ds-pipe-label")].map((label) => label.textContent)).toEqual([
      "Pipeline",
      "Flow and quality",
      "Runtime",
      "Containers and route",
      "Decisions and recovery",
      "Logs",
    ]);
    openTab("Runtime");
    expect(content()).toContain("Ledger lock held: report submit");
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
        <QueueIsland data={data} selected="" onSelect={() => undefined} now={Date.parse("2026-11-08T10:00:00+00:00")} />
      </LanguageProvider>,
    );
    const rows = [...document.querySelectorAll("#orch-tickets tr[data-batch]")];
    expect(rows.map((row) => row.getAttribute("data-batch"))).toEqual(["b-new"]);
    expect(rows[0]!.children[4]?.textContent).toBe("2 ч");
  });

  test("the Duration column shows how long a finished batch took and a dash otherwise", () => {
    const base = ORCHESTRATION.ledger.batches[0];
    const created_at = "2026-11-01T08:00:00+00:00";
    const data = {
      ...ORCHESTRATION,
      ledger: {
        ...ORCHESTRATION.ledger,
        batches: [
          { ...base, batch_id: "b-done", ticket: "#901", created_at, state: "completed", completed_at: "2026-11-01T09:40:00+00:00" },
          { ...base, batch_id: "b-days", ticket: "#902", created_at, state: "completed", completed_at: "2026-11-04T11:00:00+00:00" },
          { ...base, batch_id: "b-running", ticket: "#903", created_at, state: "active", completed_at: "" },
          { ...base, batch_id: "b-unknown", ticket: "#904", created_at, state: "completed", completed_at: "" },
          { ...base, batch_id: "b-older", ticket: "#905", created_at, state: "completed" },
        ],
        stages: [],
      },
    } as unknown as OrchestrationSnapshot;
    render(
      <LanguageProvider>
        <QueueIsland data={data} selected="" onSelect={() => undefined} now={Date.parse("2026-11-08T10:00:00+00:00")} />
      </LanguageProvider>,
    );
    const table = document.querySelector("#orch-tickets table") as HTMLElement;
    const headers = [...table.querySelectorAll("thead th")].map((cell) => cell.textContent);
    expect(headers.indexOf("Длительность")).toBe(headers.length - 1);
    const durations = Object.fromEntries(
      [...table.querySelectorAll("tr[data-batch]")].map((row) => [row.getAttribute("data-batch"), row.lastElementChild?.textContent]),
    );
    expect(durations).toEqual({ "b-done": "1 ч 40 мин", "b-days": "3 дн 3 ч", "b-running": "—", "b-unknown": "—", "b-older": "—" });
  });
});
