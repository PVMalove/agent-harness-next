import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { OFFLINE_REFRESH_MS } from "../../harness/console/frontend/src/routes/Home";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import fixture from "./fixtures/home-snapshot.json";
import { FakeSocket, ManualClock, snapshotReply } from "./fake-socket";

function renderHome(snapshot: unknown = fixture, activity: unknown = undefined) {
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
  const reply = snapshotReply(socket.request("home.snapshot").id, snapshot);
  act(() => socket.reply(activity === undefined ? reply : { ...reply, activity }));
  return { client, socket };
}

const headings = (level: number) =>
  screen.getAllByRole("heading", { level }).map((heading) => heading.textContent!.trim());
const kpis = () => document.querySelector<HTMLElement>(".ds-home-kpis")!;
const tiles = () => [...kpis().children] as HTMLElement[];

describe("Home R1 (design v4)", () => {
  beforeEach(() => {
    FakeSocket.reset();
    window.location.hash = "#/";
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  });
  afterEach(() => vi.useRealTimers());

  test("shows the mockup blocks in order with the snapshot facts in Russian", () => {
    renderHome();
    expect(headings(1)).toEqual(["Главная"]);
    expect(headings(2)).toEqual(["Топология и живые потоки", "Требует внимания", "Здоровье", "Контекст"]);
    expect(headings(3)).toEqual(["Проект", "Harness", "Runtime store", "Repo Map", "Память", "Наблюдение"]);
    expect(screen.getByRole("tab", { name: /Последние задачи · 2/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: /События · 0/ })).toBeTruthy();
    // The main column holds the KPI strip, the topology and the two cards under it; the aside the health and context.
    const main = document.querySelector(".ds-home-main")!;
    expect([...main.children].map((child) => child.className)).toEqual([
      "ds-home-kpis",
      "ds-panel ds-home-card ds-home-topo",
      "ds-home-sub",
    ]);
    const aside = document.querySelector(".ds-home-aside")!;
    expect([...aside.children].map((child) => child.id)).toEqual(["home-health", "home-context"]);

    expect(document.getElementById("health-ok")!.textContent).toBe("42");
    expect(document.getElementById("health-fail")!.textContent).toBe("2");
    const attention = document.getElementById("attention-list")!;
    expect(within(attention).getByText("skills.drift")).toBeTruthy();
    expect(within(attention).getAllByRole("img").map((icon) => icon.getAttribute("aria-label"))).toEqual([
      "ошибки",
      "ошибки",
      "внимание",
    ]);
    expect(within(attention).getAllByRole("link", { name: "Открыть" }).map((link) => link.getAttribute("href"))).toEqual([
      "#/diagnostics",
      "#/update-harness",
      "#/diagnostics",
    ]);
    const context = document.getElementById("home-context")!;
    expect(within(context).getByText("feature/issue-7")).toBeTruthy();
    expect(within(context).getByText("ledger v3 · generation-1a2b3c4d")).toBeTruthy();
    expect(within(context).getByText("full · b3e4d28")).toBeTruthy();
    // The map files with the most common extension of the map.
    expect(within(context).getByText("1 204 файлов · 612 .py")).toBeTruthy();
    expect(within(context).getByText("backend-orchestration · engineering-suite")).toBeTruthy();
  });

  test("five KPI tiles; the first is the Harness version and opens the update page", () => {
    renderHome({ ...fixture, harness: { ...fixture.harness, installed_version: "1.4.0" } });
    expect(screen.getByRole("group", { name: "Показатели Главной" })).toBe(kpis());
    expect(tiles()).toHaveLength(5);
    expect(tiles().map((tile) => tile.querySelector(".ds-home-kpi-label")!.textContent)).toEqual([
      "Версия Harness",
      "Проверки пройдено",
      "Ошибки · внимание",
      "Активные batch",
      "Поток событий/мин",
    ]);
    const version = tiles()[0]!;
    expect(version.tagName).toBe("A");
    expect(version.getAttribute("href")).toBe("#/update-harness");
    expect(version.querySelector(".ds-home-kpi-value")!.textContent).toBe("1.4.0 → 1.5.1");
    expect(version.querySelector(".ds-home-kpi-note")!.textContent).toBe("текущая → доступная");
    expect(tiles()[1]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("42 / 56");
    expect(tiles()[2]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("2 · 1");
    // No active batch count and no activity in the reply: the tiles say so instead of a number.
    expect(tiles()[3]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("нет данных");
    expect(tiles()[4]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("нет данных");
  });

  test("an up-to-date install shows one version", () => {
    renderHome();
    const version = tiles()[0]!;
    expect(version.querySelector(".ds-home-kpi-value")!.textContent).toBe("1.5.1");
    expect(version.querySelector(".ds-home-kpi-note")!.textContent).toBe("текущая версия актуальна");
  });

  test("the topology card takes the free height of the main column", () => {
    const css = readFileSync(resolve(__dirname, "../../harness/console/frontend/src/styles/ds-screen-home.css"), "utf-8")
      .replace(/\/\*[\s\S]*?\*\//g, "");
    const body = (selector: string) =>
      [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find((m) => m[1]!.trim() === selector)?.[2] ?? "";
    expect(body(".ds-home-grid")).toMatch(/flex:\s*1;/);
    expect(body(".ds-home-grid")).toMatch(/min-height:\s*0/);
    expect(body(".ds-home-topo")).toMatch(/flex:\s*1;/);
    expect(body(".ds-home-topo")).toMatch(/min-height:\s*0/);
    expect(body(".ds-home-stage")).toMatch(/flex:\s*1;/);
    expect(body(".ds-home-sub")).toMatch(/flex:\s*none/);
    expect(body(".ds-home-kpis")).toMatch(/flex:\s*none/);
    renderHome();
    expect(document.getElementById("home")!.className).toContain("ds-page");
  });

  test("the health switch: offline asks again 15 s after a reply; online asks only on request", () => {
    const { socket } = renderHome();
    const count = () => socket.sent.filter((body) => body.type === "home.snapshot").length;
    const mode = screen.getByRole("group", { name: "Режим проверки здоровья" });
    const offline = within(mode).getByRole("button", { name: "Офлайн" });
    const online = within(mode).getByRole("button", { name: "Онлайн" });
    expect(offline.getAttribute("aria-pressed")).toBe("true");
    expect(document.getElementById("home-checked")!.textContent).toBe("56 проверок · авто 15 с");
    expect(count()).toBe(1);
    act(() => vi.advanceTimersByTime(OFFLINE_REFRESH_MS));
    expect(count()).toBe(2);
    act(() => fireEvent.click(online));
    expect(online.getAttribute("aria-pressed")).toBe("true");
    expect(offline.getAttribute("aria-pressed")).toBe("false");
    expect(document.getElementById("home-checked")!.textContent).toBe("56 проверок · по запросу");
    expect(socket.request("home.snapshot")).toMatchObject({ force: true, online: true });
    act(() => socket.reply(snapshotReply(socket.request("home.snapshot").id)));
    act(() => vi.advanceTimersByTime(OFFLINE_REFRESH_MS * 2));
    expect(count()).toBe(3);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Проверить" })));
    expect(count()).toBe(4);
    expect(socket.request("home.snapshot")).toMatchObject({ force: true, online: true });
  });

  test("health areas: the worst state as one dot and count, each opening its page", () => {
    renderHome();
    const areas = [...document.querySelectorAll<HTMLAnchorElement>("#home-areas .ds-home-area")];
    expect(areas.map((area) => area.querySelector("b")!.textContent)).toEqual(["1 ош.", "1 ош.", "1 вним.", "ok"]);
    expect(areas.map((area) => area.getAttribute("href"))).toEqual([
      "#/diagnostics",
      "#/update-harness",
      "#/diagnostics",
      "#/update-harness",
    ]);
    expect(areas[0]!.getAttribute("aria-description")).toMatch(/пройдено 5, внимание 0, ошибки 1, пропущено 2$/);
    expect(screen.getByRole("img", { name: "пройдено: 42; внимание: 1; ошибки: 2; пропущено: 11" })).toBeTruthy();
  });

  test("says how many problems are listed of how many", () => {
    renderHome();
    const count = document.getElementById("problem-count")!;
    expect(count.textContent).toBe("3 / 5");
    expect(count.getAttribute("aria-label")).toBe("2 ошибки · 1 предупреждение · 3 / 5");
  });

  test("facts without a source show an explicit no-data state, never a demo value", () => {
    renderHome({ ...fixture, project: null, recent_sessions: [], runtime: null, store: { ...fixture.store, authority: "runtime-store", schema: 4, db_schema: 9, cutover_at: null } });
    expect(within(document.getElementById("home-tasks")!).getByText("Сессий в ledger нет")).toBeTruthy();
    const context = document.getElementById("home-context")!;
    expect(context.textContent).toContain("DB v9 · ledger v4");
    expect(document.getElementById("home-contour")!.textContent).toContain("DB v9 · ledger v4");
    const branch = within(context).getByText("Ветка").parentElement!;
    expect(branch.querySelector("dd")!.textContent).toBe("нет данных");
    expect(branch.querySelector("dd")!.getAttribute("title")).toBe("Недоступно в текущем снимке");
    const limit = within(context).getByText("Лимит").parentElement!;
    expect(limit.querySelector("dd")!.textContent).toBe("нет данных");
    expect(document.getElementById("home-contour")!.textContent).not.toContain("2.0.0");
    // A runtime that did not answer has no uptime: a dash, not the mockup's sample.
    expect(document.getElementById("home-inspector")!.textContent).toContain("Rust runtime");
    expect(document.getElementById("home-inspector")!.querySelector(".ds-home-pill")!.textContent).toBe("—");
  });

  test("switches to English in place", () => {
    renderHome();
    act(() => fireEvent.click(document.getElementById("language-toggle")!));
    expect(headings(2)).toEqual(["Topology and live flows", "Requires attention", "Health", "Context"]);
    expect(tiles()[0]!.querySelector(".ds-home-kpi-note")!.textContent).toBe("the current version is up to date");
    expect(document.getElementById("home-checked")!.textContent).toBe("56 checks · auto 15 s");
    expect(document.documentElement.lang).toBe("en");
  });

  test("orchestration events refresh Home without a reload", () => {
    const { socket } = renderHome();
    const subscription = socket.request("orchestration.subscribe").id;
    act(() =>
      socket.reply({ v: 1, id: subscription, type: "orchestration.subscribe", ok: true, kind: "events", cursor: "j-1", events: [{}] }),
    );
    act(() =>
      socket.reply({ v: 1, id: subscription, type: "orchestration.subscribe", ok: true, kind: "events", cursor: "j-2", events: [{}] }),
    );
    act(() => vi.advanceTimersByTime(1000));
    const requests = socket.sent.filter((body) => body.type === "home.snapshot");
    expect(requests).toHaveLength(2);
    expect(requests[1]).toMatchObject({ force: false });
    const changed = { ...fixture, health: { ...fixture.health, ok: 43 } };
    act(() => socket.reply(snapshotReply(requests[1]!.id, changed)));
    expect(document.getElementById("health-ok")!.textContent).toBe("43");
  });
});

describe("Home cards", () => {
  beforeEach(() => {
    FakeSocket.reset();
    window.location.hash = "#/";
  });

  test("attention shows the localized check title, the id only as a hint", () => {
    renderHome({
      ...fixture,
      problems: [{ status: "fail", id: "files.skill_snapshot", message: "differs", group: "files" }],
      problems_total: 1,
    });
    const attention = document.getElementById("attention-list")!;
    expect(within(attention).getByText("Снимок скиллов")).toBeTruthy();
    expect(attention.querySelector("b")!.textContent).not.toContain("files.skill_snapshot");
    expect(document.getElementById("problem-count")!.getAttribute("aria-label")).toContain("1 ошибка");
  });

  test("a map of another commit is shown as stale for HEAD with a Rebuild action", () => {
    renderHome({
      ...fixture,
      repo_map: {
        ...fixture.repo_map,
        head_map: null,
        stale_map: { origin: "кэш", commit: "7ff379f", files: 35, edges: 80, estimated_tokens: 16000 },
      },
    });
    const context = document.getElementById("home-context")!;
    expect(within(context).getByText(/устарела для HEAD/)).toBeTruthy();
    expect(within(context).getByRole("link", { name: /Перестроить/ }).getAttribute("href")).toBe("#/repo-map");
  });

  test("recent tasks: ticket, branch, localized status and duration", () => {
    renderHome();
    const rows = [...document.querySelectorAll("#home-tasks .ds-home-task")];
    expect(rows.map((row) => row.querySelector(".ds-home-task-id")!.textContent)).toEqual(["#7", "#6"]);
    // The tracker title, the branch as its hint; a ticket without a read title shows the branch.
    const title = rows[0]!.querySelector(".ds-home-task-title")!;
    expect(title.textContent).toBe("Ранний сбой worker и наблюдение за запуском");
    expect(title.getAttribute("title")).toBe("feature/issue-7");
    expect(rows[1]!.querySelector(".ds-home-task-title")!.textContent).toBe("feature/issue-6");
    expect(rows[1]!.querySelector(".ds-home-task-title")!.getAttribute("title")).toBe(
      "Название задачи пока не прочитано из трекера; показана ветка",
    );
    expect(rows[0]!.querySelector(".ds-home-task-status")!.textContent).toBe("В работе");
    expect(rows[0]!.querySelector(".ds-home-task-status .ds-dot")!.className).toBe("ds-dot ds-dot-ok");
    expect(rows[1]!.querySelector(".ds-home-task-status .ds-dot")!.className).toBe("ds-dot");
    expect(rows[0]!.querySelector(".ds-home-task-time")!.textContent).toBe("2 мин");
    expect(rows[1]!.querySelector(".ds-home-task-time")!.textContent).toBe("31 мин");
    expect(rows[0]!.getAttribute("href")).toBe("#/orchestration");
  });

  test("the session route marks the running step with the live pulse and counts the stages", () => {
    renderHome();
    const route = screen.getByRole("group", { name: "Маршрут сессии #7" });
    expect(route.querySelector(".ds-home-route-head")!.textContent).toBe("Маршрут #7этап 2 из 2");
    const steps = [...route.querySelectorAll(".ds-home-step")];
    expect(steps.map((step) => step.querySelector(".ds-home-step-name")!.textContent)).toEqual(["Architect", "Developer"]);
    expect(steps.map((step) => step.getAttribute("title"))).toEqual(["Отчёт получен", "Выполняется"]);
    expect(steps[1]!.className).toContain("ds-home-step-current");
    expect(steps[1]!.querySelector(".ds-dot")!.className).toBe("ds-dot ds-dot-live ds-dot-live-pulse");
    expect(steps[0]!.querySelector(".ds-dot")!.className).toBe("ds-dot ds-dot-ok");
  });

  test("a long route keeps the latest five steps and marks the earlier ones", () => {
    const route = ["architect", "developer", "code-review", "developer", "code-review", "qa", "developer"].map((role, index, all) => ({
      role,
      state: index === all.length - 1 ? "working" : "reported",
    }));
    renderHome({ ...fixture, recent_sessions: [{ ...fixture.recent_sessions[0], route }] });
    const group = screen.getByRole("group", { name: "Маршрут сессии #7" });
    expect(group.querySelector(".ds-home-route-more")!.textContent).toBe("+2");
    expect([...group.querySelectorAll(".ds-home-step-name")].map((name) => name.textContent)).toEqual([
      "Review",
      "Developer",
      "Review",
      "QA",
      "Developer",
    ]);
    expect(group.querySelector(".ds-home-route-head")!.textContent).toContain("этап 7 из 7");
  });
});

const ACTIVITY = {
  window_seconds: 300,
  events_per_minute: 1.4,
  links: [
    { link: "decision", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    { link: "typed", events_per_minute: 1.2, last_event_age_seconds: 4.4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    { link: "write", events_per_minute: 0.2, last_event_age_seconds: 200, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    { link: "launch", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    { link: "audit", events_per_minute: 1.4, last_event_age_seconds: 4.4, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
    { link: "receipts", events_per_minute: 0, last_event_age_seconds: null, failures_in_window: 0, last_failure_age_seconds: null, last_success_age_seconds: null },
  ],
  last_event_age_seconds: 4.4,
  events_total_window: 7,
};

const edges = () => Array.from(document.querySelectorAll("#home-contour .ds-home-edge"));
const liveEdges = () => edges().map((edge) => edge.classList.contains("ds-home-edge-live"));
const counter = (link: string) => document.querySelector(`#home-contour li[data-link="${link}"]`)!;
const node = (id: string) => document.querySelector<HTMLElement>(`#home-contour [data-node="${id}"]`)!;

describe("Home topology and live flows", () => {
  beforeEach(() => {
    FakeSocket.reset();
    window.location.hash = "#/";
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "Date"] });
  });
  afterEach(() => vi.useRealTimers());

  test("without activity every link is static and says there is no data, with no numbers of its own", () => {
    renderHome(fixture, null);
    expect(edges()).toHaveLength(6);
    expect(liveEdges().filter(Boolean)).toHaveLength(0);
    for (const link of ["decision", "typed", "write", "launch", "audit", "receipts"]) {
      expect(counter(link).textContent).toBe(`${link}нет данных`);
    }
    expect(document.getElementById("home-contour")!.textContent).not.toMatch(/\/м|назад/);
    expect(tiles()[4]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("нет данных");
  });

  test("a link with fresh events moves; an old or empty one does not; values are the payload's", () => {
    renderHome(fixture, ACTIVITY);
    // decision, typed, write, launch, audit, receipts
    expect(liveEdges()).toEqual([false, true, false, false, true, false]);
    expect(counter("typed").textContent).toBe("typed1.2/м · 4 с");
    expect(counter("typed").querySelector("b")!.getAttribute("title")).toBe("1.2/мин · 4 с назад");
    expect(counter("write").textContent).toBe("write0.2/м · 3 мин");
    expect(counter("launch").textContent).toBe("launchнет событий");
    expect(counter("typed").classList.contains("ds-home-flow-chip-live")).toBe(true);
    expect(document.querySelector('#home-contour g[data-link="typed"] .ds-home-rate')!.textContent).toBe("1.2/м");
    expect(document.getElementById("home-contour")!.textContent).toContain("live · 1.4 соб/мин");
    expect(tiles()[4]!.querySelector(".ds-home-kpi-value")!.textContent).toBe("1.4");
    expect(document.getElementById("home-context")!.textContent).toContain("300 с");
  });

  test("the runtime node shows its uptime and the supervisor its live workers", () => {
    vi.setSystemTime(new Date("2026-11-09T10:12:00Z"));
    renderHome(fixture, ACTIVITY);
    const metric = (node: string) => document.querySelector(`g[data-node="${node}"] .ds-home-node-metric`)!.textContent;
    expect(metric("runtime")).toBe("3ч 12м");
    expect(metric("supervisor")).toBe("1 ворк.");
    act(() => fireEvent.click(node("supervisor")));
    expect(document.getElementById("home-inspector")!.textContent).toContain("Сейчас запущено или работает dispatch: 1.");
  });

  test("without a runtime start or a readable ledger the nodes say no number", () => {
    renderHome({ ...fixture, runtime: { started_at: null }, active_workers: null }, ACTIVITY);
    const metric = (node: string) => document.querySelector(`g[data-node="${node}"] .ds-home-node-metric`)!.textContent;
    expect(metric("runtime")).toBe("—");
    expect(metric("supervisor")).toBe("—");
  });

  test("a link whose last failure is newer than its last success is drawn as failing", () => {
    const failing = {
      ...ACTIVITY,
      links: ACTIVITY.links.map((item) =>
        item.link === "launch"
          ? { ...item, events_per_minute: 0.2, last_event_age_seconds: 8, failures_in_window: 1, last_failure_age_seconds: 8, last_success_age_seconds: null }
          : item,
      ),
    };
    renderHome(fixture, failing);
    const edge = document.querySelector('#home-contour g[data-link="launch"]')!;
    expect(edge.classList.contains("ds-home-edge-err")).toBe(true);
    expect(edge.classList.contains("ds-home-edge-live")).toBe(false);
    expect(edge.querySelector(".ds-home-flow-err")).not.toBeNull();
    expect(edge.querySelector(".ds-home-rate")!.classList.contains("ds-home-rate-err")).toBe(true);
    expect(counter("launch").classList.contains("ds-home-flow-chip-err")).toBe(true);
    expect(counter("launch").querySelector(".ds-dot")!.className).toBe("ds-dot ds-dot-err");
    expect(counter("launch").textContent).toBe("launchсбой · 8 с");
    expect(document.querySelector('g[data-node="supervisor"] .ds-home-node-dot')!.getAttribute("class")).toContain("ds-home-node-dot-err");
    expect(document.getElementById("home-contour")!.textContent).toContain("сбой · launch");
    // A link without failures keeps its own state.
    expect(document.querySelector('#home-contour g[data-link="typed"]')!.classList.contains("ds-home-edge-err")).toBe(false);
  });

  test("a link stops moving by itself when no new reply comes", () => {
    renderHome(fixture, ACTIVITY);
    expect(counter("typed").classList.contains("ds-home-flow-chip-live")).toBe(true);
    // The last typed event was 4.4 s old at the reply: one minute later it is past the threshold.
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(counter("typed").classList.contains("ds-home-flow-chip-live")).toBe(false);
    expect(liveEdges().filter(Boolean)).toHaveLength(0);
    expect(counter("typed").textContent).toBe("typed1.2/м · 64 с");
  });

  test("a malformed activity is dropped as no data, the snapshot stays", () => {
    renderHome(fixture, { ...ACTIVITY, links: "x" });
    expect(liveEdges().filter(Boolean)).toHaveLength(0);
    expect(document.getElementById("health-ok")!.textContent).toBe("42");
  });

  test("a node opens in the inspector by click or keyboard and dims the links it does not join", () => {
    renderHome(fixture, ACTIVITY);
    const inspector = document.getElementById("home-inspector")!;
    expect(inspector.textContent).toContain("Rust runtime");
    expect(document.querySelector('g[data-link="decision"]')!.classList.contains("ds-home-edge-dim")).toBe(true);
    const sqlite = node("sqlite");
    act(() => fireEvent.click(sqlite));
    expect(sqlite.getAttribute("aria-pressed")).toBe("true");
    expect(inspector.textContent).toContain("generation generation-1a2b3c4d, cutover не выполнен");
    expect(inspector.querySelector(".ds-home-pill")!.textContent).toBe("0.2/м");
    expect(document.querySelector('g[data-link="write"]')!.classList.contains("ds-home-edge-dim")).toBe(false);
    expect(document.querySelector('g[data-link="typed"]')!.classList.contains("ds-home-edge-dim")).toBe(true);
    const audit = node("audit");
    act(() => fireEvent.keyDown(audit, { key: "Enter" }));
    expect(inspector.textContent).toContain("1240 записей");
  });

  test("recent events: an empty state first, then the events newest first", () => {
    const { socket } = renderHome(fixture, null);
    act(() => fireEvent.click(screen.getByRole("tab", { name: /События/ })));
    expect(document.getElementById("home-events")!.textContent).toContain("Событий с момента открытия консоли не было");
    const subscription = socket.request("orchestration.subscribe").id;
    const events = [
      { seq: 1, observed_at: "2026-11-13T12:00:01+00:00", event: "batch.transition", batch_id: "b-1", ticket: "#1", from: null, to: "active" },
      { seq: 2, observed_at: "2026-11-13T12:00:09+00:00", event: "dispatch.transition", batch_id: "b-1", role: "developer", from: "queued", to: "working" },
      { junk: true },
    ];
    act(() =>
      socket.reply({ v: 1, id: subscription, type: "orchestration.subscribe", ok: true, kind: "events", cursor: "j-2", events }),
    );
    expect(screen.getByRole("tab", { name: /События · 2/ })).toBeTruthy();
    const rows = Array.from(document.querySelectorAll("#home-events li")).map((row) => row.textContent);
    // Event times are local, like the page's other clocks.
    const local = (iso: string) => new Intl.DateTimeFormat("ru", { timeStyle: "medium" }).format(new Date(iso));
    expect(rows).toEqual([
      `${local("2026-11-13T12:00:09Z")}dispatch.transition · developer · queued → working`,
      `${local("2026-11-13T12:00:01Z")}batch.transition · — → active`,
    ]);
  });
});
