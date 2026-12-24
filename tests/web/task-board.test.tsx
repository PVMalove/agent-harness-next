import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { SPEC_KEY } from "../../harness/console/frontend/src/board/format";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import SPECS from "./fixtures/task-board-specs.json";
import STALE from "./fixtures/task-board-stale.json";
import BOARD from "./fixtures/task-board.json";

const answered = new Set<unknown>();

/** Answer every open request of `type` with `value` as a paged snapshot. */
function answer(socket: FakeSocket, type: string, value: unknown) {
  for (const body of socket.sent.filter((sent) => sent.type === type && !answered.has(sent.id))) {
    answered.add(body.id);
    act(() => socket.reply(screenPage(body.id, type, JSON.stringify(value), { cached: false, age: 0 })));
  }
}

function renderBoard(options: { specs?: unknown; board?: unknown; language?: string } = {}) {
  window.location.hash = `#/board${options.language ?? ""}`;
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
  answer(socket, "task_board.specs", options.specs ?? SPECS);
  if (options.board !== null) answer(socket, "task_board.snapshot", options.board ?? BOARD);
  return socket;
}

const boards = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "task_board.snapshot");
const content = () => document.querySelector("main#content")?.textContent ?? "";
const cards = () => [...document.querySelectorAll("[data-board-ticket]")].map((card) => card.getAttribute("data-board-ticket"));
const counters = () => [...document.querySelectorAll(".ds-bd-count")].map((count) => count.textContent);

function events(socket: FakeSocket, list: unknown[]) {
  const subscription = socket.request("orchestration.subscribe").id;
  act(() =>
    socket.reply({ v: 1, id: subscription, type: "orchestration.subscribe", ok: true, kind: "events", cursor: "j-1", events: list }),
  );
}

describe("the Task Board route", () => {
  beforeEach(() => {
    FakeSocket.reset();
    answered.clear();
    window.localStorage.clear();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("#/board?ticket=<id> opens that ticket's card, as the session route «Открыть задачу» asks", () => {
    renderBoard({ language: "?ticket=%23512" });
    const dialog = document.querySelector("dialog")!;
    expect(dialog).not.toBeNull();
    expect(dialog.textContent).toContain("Источник данных доски");
  });

  test("the card opens the drawer, whose foot carries the tracker link with the external icon", () => {
    renderBoard();
    expect(document.querySelector('[data-board-ticket="#512"] a')).toBeNull();
    expect(document.querySelector('[data-board-ticket="#512"] .ds-bd-card-foot')?.textContent).toBe("3 крит.Открыть →");
    act(() => fireEvent.click(document.querySelector('[data-board-ticket="#512"]') as HTMLElement));
    const link = document.querySelector("#board-ticket .ds-bd-drawer-foot a")!;
    expect(link.textContent).toBe("Открыть в трекере ");
    expect(link.querySelector("svg")).not.toBeNull();
  });

  test("shows the spec switcher, KPIs and five columns with their card counters", () => {
    const socket = renderBoard();
    expect(socket.request("task_board.specs")).toMatchObject({ force: false });
    expect(socket.request("task_board.snapshot")).toMatchObject({ spec: "#501", force: false });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Доска задач");
    const columns = [...document.querySelectorAll("[data-board-col]")].map((column) => column.getAttribute("data-board-col"));
    expect(columns).toEqual(["backlog", "ready", "progress", "review", "done"]);
    expect(counters()).toEqual(["2", "2", "1", "1", "1"]);
    expect(cards()).toEqual(["#511", "#516", "#512", "#517", "#513", "#514", "#515"]);
    // v4: the facts sit beside the title; the spec select says the spec once, without repeating counts.
    const facts = [...document.querySelectorAll("#board-kpis > span")].map((fact) => fact.textContent);
    expect(facts).toEqual(["Открыто 6", "Блокеров 1", "В batch 2", "Снимок 0 с назад"]);
    expect(document.querySelector("#board-kpis > span")?.getAttribute("title")).toBe("из 7 задач");
    const options = [...document.querySelectorAll("#board-spec option")].map((option) => option.textContent);
    expect(options).toEqual(["#501 · Синтетическая спека доски", "#502 · Вторая синтетическая спека"]);
    expect([...document.querySelectorAll("#board-spec option")].map((option) => option.getAttribute("title"))).toEqual(["7 задач", "нет данных"]);
    expect(document.querySelector("#board-count")?.textContent).toBe("7 из 7");
    expect(content()).toContain("developer");
    expect(content()).toContain("блокер #512");
  });

  test("a narrow screen jumps between the scrolling columns from an index with their counters", () => {
    renderBoard();
    const index = screen.getByRole("navigation", { name: "Колонки доски" });
    const jumps = [...index.querySelectorAll("button")];
    expect(jumps.map((jump) => jump.textContent)).toEqual(["Бэклог2", "Готово к работе2", "В работе1", "Review / QA1", "Готово1"]);
    const review = document.querySelector<HTMLElement>('[data-board-col="review"]')!;
    const scrolled = vi.fn();
    review.scrollIntoView = scrolled;
    act(() => fireEvent.click(jumps[3]!));
    expect(scrolled).toHaveBeenCalledWith({ block: "nearest", inline: "start" });
  });

  test("remembers the chosen spec in this browser", () => {
    window.localStorage.setItem(SPEC_KEY, "#502");
    const socket = renderBoard({ board: null });
    expect(socket.request("task_board.snapshot")).toMatchObject({ spec: "#502" });
    answer(socket, "task_board.snapshot", BOARD);
    act(() => fireEvent.change(document.querySelector("#board-spec") as HTMLElement, { target: { value: "#501" } }));
    expect(window.localStorage.getItem(SPEC_KEY)).toBe("#501");
    expect(socket.request("task_board.snapshot")).toMatchObject({ spec: "#501" });
  });

  test("a remembered spec the tracker no longer lists falls back to the first", () => {
    window.localStorage.setItem(SPEC_KEY, "#999");
    const socket = renderBoard();
    // The remembered spec is asked in parallel with the specs; the listing then picks the first.
    expect(boards(socket).map((body) => body.spec)).toEqual(["#999", "#501"]);
  });

  test("the remembered spec's board is asked before the specs answer, over the drawn frame", () => {
    window.localStorage.setItem(SPEC_KEY, "#502");
    window.location.hash = "#/board";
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
    expect(socket.sent.some((body) => body.type === "task_board.specs")).toBe(true);
    expect(boards(socket).map((body) => body.spec)).toEqual(["#502"]);
    expect(document.querySelectorAll("[data-board-frame] [data-board-col]")).toHaveLength(5);
    const mascot = document.querySelector("#board-updating .ds-bd-mascot");
    expect(mascot).not.toBeNull();
    expect(mascot?.getAttribute("width")).toBe("32");
    expect(mascot?.getAttribute("height")).toBe("43");
    const css = readFileSync(
      resolve(__dirname, "../../harness/console/frontend/src/styles/ds-screen-board.css"),
      "utf-8",
    );
    const bodyRule = /\.ds-bd-updating-body\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(bodyRule).not.toContain("radial-gradient");
    expect(css).toMatch(/\.ds-bd-mascot-stage\s*\{[^}]*width:\s*32px;[^}]*height:\s*56px;/);
    expect(css).toMatch(/\.ds-bd-mascot\s*\{[^}]*width:\s*32px;[^}]*height:\s*43px;/);
    answer(socket, "task_board.snapshot", BOARD);
    expect(cards()).toHaveLength(7);
    expect(document.querySelector("#board-updating")).toBeNull();
  });

  test("the spec row finds a spec by its number on Enter, never per keystroke, and names a number it does not know", () => {
    const socket = renderBoard();
    const field = () => screen.getByRole("searchbox", { name: "Найти спеку по номеру" });
    const asked = boards(socket).length;
    expect((document.querySelector("#board-spec") as HTMLSelectElement).value).toBe("#501");
    for (const typed of ["5", "50", "502"]) act(() => fireEvent.change(field(), { target: { value: typed } }));
    expect(boards(socket)).toHaveLength(asked);
    expect((document.querySelector("#board-spec") as HTMLSelectElement).value).toBe("#501");
    expect(document.querySelector("#board-spec-missing")).toBeNull();
    act(() => fireEvent.submit(field().closest("form")!));
    expect((document.querySelector("#board-spec") as HTMLSelectElement).value).toBe("#502");
    expect(boards(socket)).toHaveLength(asked + 1);
    expect(boards(socket).at(-1)).toMatchObject({ spec: "#502" });
    expect(window.localStorage.getItem(SPEC_KEY)).toBe("#502");
    act(() => fireEvent.change(field(), { target: { value: "77" } }));
    expect(document.querySelector("#board-spec-missing")).toBeNull();
    act(() => fireEvent.submit(field().closest("form")!));
    expect(document.querySelector("#board-spec-missing")?.textContent).toBe("Спека #77 не найдена");
  });

  test("search, priority and only-without-blockers narrow the cards and the column counters", () => {
    renderBoard();
    expect(counters()).toEqual(["2", "2", "1", "1", "1"]);
    const search = document.querySelector("#board-search") as HTMLElement;
    act(() => fireEvent.change(search, { target: { value: "фильтры" } }));
    expect(cards()).toEqual(["#513"]);
    expect(document.querySelector("#board-count")?.textContent).toBe("1 из 7");
    expect(counters()).toEqual(["0", "0", "1", "0", "0"]);
    act(() => fireEvent.change(search, { target: { value: "docs/board.md" } }));
    expect(cards()).toEqual(["#512"]);
    act(() => fireEvent.change(search, { target: { value: "нужен источник" } }));
    expect(cards()).toEqual(["#511"]);
    act(() => fireEvent.click(document.querySelector("#board-reset") as HTMLElement));
    expect(cards()).toHaveLength(7);
    expect(counters()).toEqual(["2", "2", "1", "1", "1"]);
    expect(document.querySelector("#board-reset")).toBeNull();
    act(() => fireEvent.click(screen.getByRole("button", { name: "P1" })));
    expect(screen.getByRole("button", { name: "P1" }).getAttribute("aria-pressed")).toBe("true");
    expect(cards()).toEqual(["#511", "#517"]);
    expect(counters()).toEqual(["1", "1", "0", "0", "0"]);
    act(() => fireEvent.click(screen.getByRole("switch", { name: "Без блокеров" })));
    expect(screen.getByRole("switch", { name: "Без блокеров" }).getAttribute("aria-checked")).toBe("true");
    expect(cards()).toEqual(["#517"]);
    expect(counters()).toEqual(["0", "1", "0", "0", "0"]);
    expect(document.querySelectorAll(".ds-bd-empty")).toHaveLength(4);
  });

  test("the search field shows a magnifier hidden from screen readers", () => {
    renderBoard();
    const search = document.querySelector("#board-bar label.ds-bd-search") as HTMLElement;
    const icon = search.querySelector("svg.hi") as SVGElement;

    expect(icon).not.toBeNull();
    expect(icon.getAttribute("aria-hidden")).toBe("true");
    expect(icon.nextElementSibling).toBe(search.querySelector("input#board-search"));
    expect(screen.getByRole("searchbox", { name: "Поиск задач" })).toBe(search.querySelector("input"));
  });

  test("Refresh asks for the specs and the board with force and shows the refreshing state", () => {
    const socket = renderBoard();
    act(() => fireEvent.click(document.querySelector("#board-refresh") as HTMLElement));
    expect(socket.request("task_board.specs")).toMatchObject({ force: true });
    expect(socket.request("task_board.snapshot")).toMatchObject({ spec: "#501", force: true });
    expect(document.querySelector('[data-board-state="loading"]')).toBeNull();
    expect(document.querySelectorAll("[data-board-frame] [data-board-col]")).toHaveLength(5);
    expect(document.querySelector("#board-updating .ds-bd-mascot")).not.toBeNull();
    answer(socket, "task_board.specs", SPECS);
    answer(socket, "task_board.snapshot", BOARD);
    expect(document.querySelector("#board-updating")).toBeNull();
    expect(cards()).toHaveLength(7);
  });

  test("a ledger event of a board ticket or batch asks for the board once, with force", () => {
    const socket = renderBoard();
    expect(boards(socket)).toHaveLength(1);
    events(socket, [
      { event: "batch.transition", batch_id: "b-new", ticket: "#511", from: null, to: "active" },
      { event: "dispatch.transition", batch_id: "b-513", dispatch_id: "d-9", role: "qa", from: null, to: "working" },
    ]);
    expect(boards(socket)).toHaveLength(2);
    expect(boards(socket)[1]).toMatchObject({ spec: "#501", force: true });
    answer(socket, "task_board.snapshot", BOARD);
    events(socket, [{ event: "dispatch.transition", batch_id: "b-513", dispatch_id: "d-9", role: "qa", from: "working", to: "reported" }]);
    expect(boards(socket)).toHaveLength(3);
    answer(socket, "task_board.snapshot", BOARD);
    events(socket, [{ event: "batch.transition", batch_id: "b-x", ticket: "#777", from: null, to: "active" }, {}]);
    expect(boards(socket)).toHaveLength(3);
    // Background refreshes keep the columns on screen.
    expect(document.querySelector('[data-board-state="loading"]')).toBeNull();
  });

  test("without events the board is asked again after the snapshot TTL", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const socket = renderBoard();
    act(() => vi.advanceTimersByTime(59000));
    expect(boards(socket)).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1000));
    expect(boards(socket)).toHaveLength(2);
    expect(boards(socket)[1]).toMatchObject({ spec: "#501", force: false });
  });

  test("an unavailable tracker shows the last snapshot, its age and the reason", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const socket = renderBoard({ board: STALE });
    const banner = document.querySelector("#board-banner")?.textContent ?? "";
    expect(banner).toContain("Трекер недоступен.");
    expect(banner).toContain("Нет доступа к трекеру: tracker login required");
    expect(banner).toContain("Показан снимок 1 мин назад.");
    expect(cards()).toHaveLength(7);
    expect(document.querySelector("#board-age")?.textContent).toBe("1 мин");
    expect(document.querySelector("#board-kpis")?.textContent).toContain("трекер недоступен");
    // A stale answer is asked again after a whole TTL, never at once.
    act(() => vi.advanceTimersByTime(59000));
    expect(boards(socket)).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1000));
    expect(boards(socket)).toHaveLength(2);
  });

  test("a tracker that never answered shows the reason without a false empty state", () => {
    const empty = { ...SPECS, specs: [], stale: { reason: "timeout", message: "" }, age_seconds: null };
    renderBoard({ specs: empty, board: null });
    expect(content()).toContain("Трекер не ответил вовремя");
    expect(content()).toContain("Снимка доски ещё нет");
    expect(content()).not.toContain("Спек пока нет");
  });

  test("the no-specs, empty-board and first-load states", () => {
    const socket = renderBoard({ specs: { ...SPECS, specs: [] }, board: null });
    expect(document.querySelector('[data-board-state="nospecs"]')?.textContent).toContain("Спек пока нет");
    expect(boards(socket)).toHaveLength(0);
    FakeSocket.reset();
    answered.clear();
    document.body.innerHTML = "";
    const next = renderBoard({ board: null });
    expect(document.querySelectorAll("[data-board-frame] [data-board-col]")).toHaveLength(5);
    expect(document.querySelector("#board-updating .ds-bd-mascot")).not.toBeNull();
    answer(next, "task_board.snapshot", {
      ...BOARD,
      tickets: [],
      columns: BOARD.columns.map((column) => ({ ...column, count: 0 })),
      kpis: { open: 0, total: 0, with_open_blockers: 0, active_batch: 0 },
    });
    expect(document.querySelector('[data-board-state="empty"]')?.textContent).toContain("На доске нет задач");
  });

  test("ticket text stays plain text and a non-http link is not rendered", () => {
    renderBoard();
    const card = document.querySelector('[data-board-ticket="#516"]') as HTMLElement;
    expect(card.querySelector("h3")?.textContent).toBe("<script>alert(1)</script> Небезопасный заголовок");
    expect(card.querySelector("p")?.textContent).toBe("<img src=x onerror=alert(1)> **жирный** текст");
    expect(document.querySelector("main#content script, main#content img, main#content strong")).toBeNull();
    expect(card.querySelector("a")).toBeNull();
    act(() => fireEvent.click(document.querySelector('[data-board-ticket="#511"]') as HTMLElement));
    const safe = document.querySelector("#board-issue") as HTMLAnchorElement;
    expect(safe.getAttribute("href")).toBe("https://tracker.example.test/acme/app/issues/511");
    expect(safe.getAttribute("rel")).toBe("noopener noreferrer");
  });

  test("«Список» shows the filtered cards as one table whose row opens the drawer; «Доска» brings the columns back", () => {
    renderBoard();
    expect(screen.getByRole("button", { name: "Доска" }).getAttribute("aria-pressed")).toBe("true");
    act(() => fireEvent.click(screen.getByRole("button", { name: "Список" })));
    expect(document.querySelector("[data-board-col]")).toBeNull();
    const rows = () => [...document.querySelectorAll("#board-list [data-board-row]")].map((row) => row.getAttribute("data-board-row"));
    expect(rows()).toEqual(["#511", "#516", "#512", "#517", "#513", "#514", "#515"]);
    const row = document.querySelector('#board-list [data-board-row="#513"]')!;
    expect([...row.querySelectorAll("td")].map((cell) => cell.textContent)).toEqual([
      "#513",
      expect.stringContaining("") as unknown as string,
      "В работе",
      " P2 · 2 SP",
      "fast developer",
      "—",
    ]);
    act(() => fireEvent.change(document.querySelector("#board-search") as HTMLElement, { target: { value: "фильтры" } }));
    expect(rows()).toEqual(["#513"]);
    act(() => fireEvent.click(screen.getByRole("button", { name: "#513" })));
    expect(document.querySelector("#board-ticket h2")?.textContent).toBe(BOARD.tickets.find((ticket) => ticket.id === "#513")!.title);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Закрыть" })));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Доска" })));
    expect(document.querySelectorAll("[data-board-col]")).toHaveLength(5);
  });

  test("labels follow the language", () => {
    renderBoard({ language: "?lang=en" });
    const names = [...document.querySelectorAll(".ds-bd-col-name")].map((name) => name.textContent);
    expect(names).toEqual(["Backlog", "Ready", "In progress", "Review / QA", "Done"]);
    expect(document.querySelector("#board-count")?.textContent).toBe("7 of 7");
    expect(content()).toContain("2 crit.");
    expect(document.querySelector("#board-kpis")?.textContent).toContain("Blockers 1");
    expect(screen.getByRole("button", { name: "List" })).toBeTruthy();
  });
});

describe("the board card (#1092)", () => {
  beforeEach(() => {
    FakeSocket.reset();
    answered.clear();
    window.localStorage.clear();
  });

  const card = (id: string) => document.querySelector(`[data-board-ticket="${id}"]`)!;
  const meta = (id: string) => card(id).querySelector(".ds-bd-card-top")!.textContent;
  const chips = (id: string) => [...card(id).querySelectorAll(".ds-bd-tag")].map((chip) => chip.textContent);

  test("shows the priority and story points; a ticket without them shows no badge", () => {
    renderBoard();
    expect(meta("#511")).toBe("#511P13 SP");
    expect(meta("#512")).toBe("#512P05 SP");
    expect(meta("#516")).toBe("#516");
  });

  test("names the implementation type from the command: full, fast, guide; the command is its tooltip", () => {
    renderBoard();
    expect(chips("#512")).toContain("full");
    expect(chips("#513")).toContain("fast");
    expect(chips("#514")).toContain("guide");
    expect(card("#513").querySelector("[data-kind]")!.getAttribute("title")).toBe("/fast-implement · быстрая");
  });

  test("shows the working dispatch role with a green dot", () => {
    renderBoard();
    const tag = card("#513").querySelector(".ds-bd-dispatch")!;
    expect(tag.textContent).toBe("developer");
    expect(tag.querySelector(".ds-bd-dot-ok")).not.toBeNull();
    expect(tag.getAttribute("title")).toBe("batch b-513 · working");
  });

  test("lists the open blockers by id; a closed or unknown one is not a badge, a free card shows none", () => {
    renderBoard();
    expect(chips("#511")).toEqual(["full", "блокер #512"]);
    expect(chips("#516")).toEqual(["full"]);
  });

  test("names more open blockers than the badges hold", () => {
    const many = {
      ...BOARD,
      tickets: BOARD.tickets.map((ticket) =>
        ticket.id === "#511"
          ? {
              ...ticket,
              open_blockers: 5,
              blockers: ["#601", "#602", "#603", "#604", "#605"].map((id) => ({ id, n: 1, why: "w", state: "open" })),
            }
          : ticket,
      ),
    };
    renderBoard({ board: many });
    expect(chips("#511")).toEqual(["full", "блокер #601, #602, #603, +2"]);
  });
});
