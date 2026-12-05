import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { sessionStatus } from "../../harness/console/frontend/src/steps/ActivityViews";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import {
  AGENT_STEP,
  CODEX_STEP,
  FakeSocket,
  ManualClock,
  jobReply,
  ORCHESTRATION_STEP,
  ROSTER,
  rosterReply,
  screenPage,
  stepsReply,
} from "./fake-socket";
import TIMELINE from "./fixtures/reports-timeline.json";
import ORCH from "./fixtures/orch-snapshot.json";

function renderActivity(dispatches: unknown = ROSTER, query = "") {
  window.location.hash = `#/agent-activity${query}`;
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
  const id = socket.request("steps.subscribe").id;
  act(() => socket.reply(rosterReply(id, true, dispatches)));
  act(() => socket.reply(stepsReply(id, [ORCHESTRATION_STEP, AGENT_STEP, CODEX_STEP])));
  return { socket, id };
}

const list = () => document.querySelector("#work-steps") as HTMLElement;
// An event of the «События» timeline: its text, and its head (number, kind, tool) apart (#1388).
const rows = () => [...list().querySelectorAll(".work-event")].map((row) => row.querySelector(".work-event-text")?.textContent);
const heads = () => [...list().querySelectorAll(".work-event")].map((row) => row.querySelector(".work-event-head")?.textContent);
const sessionTabs = () => document.querySelector("#work-session") as HTMLElement;
const sessionTab = (name: string) => act(() => fireEvent.click(within(sessionTabs()).getByRole("tab", { name })));

type StepItem = { kind: string; text: string } & Record<string, unknown>;

/** The server answers the last `worker.steps` read with one page of `steps`. */
function answerSteps(socket: FakeSocket, steps: StepItem[], page: Record<string, unknown> = {}) {
  const ask = socket.request("worker.steps");
  act(() =>
    socket.reply({
      v: 1,
      id: ask.id,
      type: "worker.steps",
      ok: true,
      page: {
        dispatch_id: ask.dispatch_id,
        source: "structured",
        structure: "available",
        state: "connected",
        reason: null,
        message: "",
        offset: Number(ask.offset) + 100,
        reset: false,
        more: false,
        last_step_age_seconds: 1,
        steps,
        ...page,
      },
    }),
  );
  return ask;
}

const DIALOGUE: StepItem[] = [
  { kind: "output", text: "Смотрю тесты" },
  { kind: "tool", text: "Read" },
  { kind: "tool-result", text: "line 1\nline 2" },
  { kind: "error", text: "boom" },
  { kind: "result", text: "Готово" },
];

describe("the agent activity route", () => {
  beforeEach(() => FakeSocket.reset());

  test("shows why an in-process worker has no steps, with its heartbeat, self-report and checkpoints", () => {
    const observation = {
      stream_reason: "in_process",
      heartbeat_at: "2026-11-05T10:20:00+00:00",
      self_report: { reported_model: "claude-opus-5-5", match: true, reported_at: "2026-11-05T10:01:00+00:00" },
      checkpoints: [{ checkpoint_id: "cp-1", commit_sha: "1111111aaaa2222", created_at: "2026-11-05T10:12:00+00:00" }],
      checkpoint_count: 1,
    };

    renderActivity([{ ...ROSTER[0], observation }, ROSTER[1]]);

    sessionTab("Выполнение");
    const panel = document.querySelector("#work-observation") as HTMLElement;
    expect(
      within(panel).getByText(
        "In-process воркер работает внутри сессии coordinator и не отдаёт поток событий. " +
          "Ход работы виден по heartbeat, self-report модели и чекпоинтам.",
      ),
    ).toBeTruthy();
    expect(within(panel).getByText("05.11.2026 10:20 UTC")).toBeTruthy();
    expect(within(panel).getByText("claude-opus-5-5")).toBeTruthy();
    expect(within(panel).getByText("совпадает с назначенной")).toBeTruthy();
    const checkpoint = panel.querySelector("[data-checkpoint='cp-1']") as HTMLElement;
    expect(within(checkpoint).getByText("1111111")).toBeTruthy();
    expect(within(checkpoint).getByText("05.11.2026 10:12 UTC")).toBeTruthy();
    expect(within(panel).queryByText(/Показаны последние/)).toBeNull();
  });

  test("tells an in-process worker without a self-report or checkpoints apart from a mismatched one", () => {
    const quiet = {
      stream_reason: "in_process",
      heartbeat_at: "",
      self_report: null,
      checkpoints: [],
      checkpoint_count: 0,
    };

    renderActivity([{ ...ROSTER[0], observation: quiet }, ROSTER[1]]);

    sessionTab("Выполнение");
    const panel = document.querySelector("#work-observation") as HTMLElement;
    expect(within(panel).getByText("—")).toBeTruthy();
    expect(within(panel).getByText("ещё не отправлен")).toBeTruthy();
    expect(within(panel).getByText("Чекпоинтов пока нет.")).toBeTruthy();
  });

  test("marks a self-report of another model and says how many checkpoints are left out", () => {
    const checkpoints = Array.from({ length: 20 }, (_, index) => ({
      checkpoint_id: `cp-${index + 6}`,
      commit_sha: "abcdef0123",
      created_at: "2026-11-05T10:12:00+00:00",
    }));
    const observation = {
      stream_reason: "in_process",
      heartbeat_at: "2026-11-05T10:20:00+00:00",
      self_report: { reported_model: "claude-sonnet-5-5", match: false, reported_at: "2026-11-05T10:01:00+00:00" },
      checkpoints,
      checkpoint_count: 25,
    };

    renderActivity([{ ...ROSTER[0], observation }, ROSTER[1]]);

    sessionTab("Выполнение");
    const panel = document.querySelector("#work-observation") as HTMLElement;
    expect(within(panel).getByText("не совпадает с назначенной")).toBeTruthy();
    expect(panel.querySelectorAll("[data-checkpoint]")).toHaveLength(20);
    expect(within(panel).getByText("Показаны последние 20 из 25.")).toBeTruthy();
  });

  test("shows a stream reason it has no text for as the server sent it", () => {
    const observation = {
      stream_reason: "future_reason",
      heartbeat_at: "",
      self_report: null,
      checkpoints: [],
      checkpoint_count: 0,
    };

    renderActivity([{ ...ROSTER[0], observation }, ROSTER[1]]);

    sessionTab("Выполнение");
    const panel = document.querySelector("#work-observation") as HTMLElement;
    expect(within(panel).getByText("future_reason")).toBeTruthy();
  });

  test("shows no in-process panel for a worker with an event stream", () => {
    renderActivity();

    sessionTab("Выполнение");
    expect(document.querySelector("#work-observation")).toBeNull();
  });

  test("the session tab is a chat: messages as bubbles, a tool call with its folded result, outcome cards", () => {
    const { socket } = renderActivity();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Ход работы");
    expect(socket.sent.filter((body) => body.type === "steps.subscribe")).toHaveLength(1);
    // The newest session is selected and its steps are read from the start of its log.
    const ask = answerSteps(socket, DIALOGUE);
    expect(ask).toMatchObject({ dispatch_id: "dispatch-dev", offset: 0 });
    const chat = document.querySelector("#work-chat") as HTMLElement;
    expect(chat.getAttribute("role")).toBe("log");
    expect(chat.querySelector(".chat-msg .chat-bubble")!.textContent).toBe("Смотрю тесты");
    expect(chat.querySelector(".chat-msg .chat-avatar [data-icon]")!.getAttribute("data-icon")).toBe("developer");
    const tool = chat.querySelector(".chat-tool") as HTMLElement;
    expect(tool.querySelector("b")!.textContent).toBe("Read");
    expect(tool.querySelector("summary")!.textContent).toBe("line 1 · ещё 1 строк");
    expect(tool.querySelector("pre")!.textContent).toBe("line 1\nline 2");
    expect([...chat.querySelectorAll(".chat-card")].map((card) => [card.getAttribute("data-kind"), card.className])).toEqual([
      ["error", "chat-card err"],
      ["result", "chat-card ok"],
    ]);
    const sources = document.querySelector(".work-sources") as HTMLElement;
    expect(within(sources).getByText("структура доступна")).toBeTruthy();
  });

  test("the mockup summary, KPI row, status chips, session route and tabs", () => {
    renderActivity();
    // The KPI tiles are gone: the header facts carry the counts, the sources sit beside the buttons.
    expect(document.querySelector("#work-summary")).toBeNull();
    expect(document.querySelector("#work-kpis")).toBeNull();
    expect(document.querySelector("#work-facts")!.textContent).toContain("2 сессий");
    expect(document.querySelector(".work-title .actions .work-sources")).not.toBeNull();
    // The route and the session tabs are one panel.
    expect(document.querySelector("#work-route")!.closest(".panel")).toBe(document.querySelector("#work-session")!.closest(".panel"));
    expect(document.querySelector("#work-route .panel-head .work-status")).toBeNull();
    const pageTabs = document.querySelector("#work-tabs") as HTMLElement;
    expect(within(pageTabs).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Обзор", "Таймлайн", "Статистика"]);
    // The session tabs of the TUI, in its order.
    expect(within(sessionTabs()).getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Сессия",
      "События",
      "Хронология batch",
      "Выполнение",
      "Доступы",
    ]);
    const chips = document.querySelector("#work-status-chips")!;
    act(() => fireEvent.click(within(chips as HTMLElement).getByRole("button", { name: /Выполняется/ })));
    expect(document.querySelectorAll(".work-sessions .work-row")).toHaveLength(2);
    const route = document.querySelector("#work-route")!;
    expect(route.textContent).toContain("Маршрут сессии #885");
    expect([...route.querySelectorAll(".work-flow-node b")].map((node) => node.textContent)).toEqual([
      "Architect",
      "Developer",
      "Review",
      "QA",
      "Publish",
      "PR",
    ]);
    act(() => fireEvent.click(within(pageTabs).getByRole("tab", { name: "Статистика" })));
    expect(document.querySelector("#work-stats")!.textContent).toContain("События в минуту");
    act(() => fireEvent.click(within(pageTabs).getByRole("tab", { name: "Таймлайн" })));
    expect(document.querySelector("#work-timeline")).not.toBeNull();
  });

  test("sessions show role icons and localized statuses; the ticket picker narrows them", () => {
    const { socket, id } = renderActivity();
    const other = { ...ROSTER[0], dispatch_id: "dispatch-qa-9", batch_id: "batch-901", ticket: "#901", role: "qa", state: "failed" };
    act(() => socket.reply(rosterReply(id, true, [other, ...ROSTER])));
    const sessions = document.querySelector(".work-sessions") as HTMLElement;
    const icons = [...sessions.querySelectorAll(".work-row .work-role [data-icon]")].map((icon) => icon.getAttribute("data-icon"));
    // The roster order: the task #901 first, then #885 with its dispatches in pipeline order.
    expect(icons).toEqual(["qa", "developer", "review"]);
    // The status is an icon; its label stays for assistive technology, and a quiet dispatch says so by its run time.
    const statuses = [...sessions.querySelectorAll(".work-row .work-status")].map((status) => status.textContent?.trim());
    expect(statuses).toEqual(["Заблокировано", "Выполняется", "Выполняется"]);
    expect(sessions.querySelector('.work-row[data-dispatch="dispatch-rev"] .work-time.silent')!.textContent).toContain("тишина");
    expect(sessions.textContent).not.toContain("working");
    const picker = screen.getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...picker.options].map((option) => option.value)).toEqual(["", "#901", "#885"]);
    act(() => fireEvent.change(picker, { target: { value: "#901" } }));
    expect([...sessions.querySelectorAll(".work-row")].map((row) => row.getAttribute("data-dispatch"))).toEqual(["dispatch-qa-9"]);
    expect(document.querySelector("#work-route")!.textContent).toContain("Маршрут сессии #901");
  });

  test("?batch= from an Orchestration card shows only that batch's dispatches until the chip is reset", () => {
    const other = { ...ROSTER[0], dispatch_id: "dispatch-qa-9", batch_id: "batch-901", ticket: "#901", role: "qa", state: "failed" };
    renderActivity([other, ...ROSTER], "?batch=batch-901");
    const sessions = document.querySelector(".work-sessions") as HTMLElement;
    const shown = () => [...sessions.querySelectorAll(".work-row")].map((row) => row.getAttribute("data-dispatch"));
    expect(shown()).toEqual(["dispatch-qa-9"]);
    const chip = document.querySelector("#work-batch-chip") as HTMLElement;
    expect(chip.textContent).toContain("batch-901");
    act(() => fireEvent.click(within(chip).getByRole("button")));
    expect(document.querySelector("#work-batch-chip")).toBeNull();
    expect(shown().length).toBe(1 + ROSTER.length);
  });

  test("sessions are grouped by task and batch in the roster order, without sorting", () => {
    const row = (dispatch_id: string, batch_id: string, ticket: string, batch_created_at: string, last_event_at: string) => ({
      ...ROSTER[0],
      dispatch_id,
      batch_id,
      ticket,
      batch_created_at,
      branch: "",
      state: "reported",
      last_event_at,
    });
    const roster = [
      row("dispatch-a", "batch-new", "#1349", "2026-11-20T10:00:00+00:00", "2026-11-01T10:00:00+00:00"),
      row("dispatch-b", "batch-new", "#1349", "2026-11-20T10:00:00+00:00", "2026-11-30T10:00:00+00:00"),
      row("dispatch-c", "batch-old", "#1349", "2026-11-02T10:00:00+00:00", "2026-11-29T10:00:00+00:00"),
      row("dispatch-d", "batch-12", "#12", "2026-11-25T10:00:00+00:00", "2026-12-01T10:00:00+00:00"),
      row("dispatch-e", "batch-none", "", "", ""),
    ];

    renderActivity(roster);

    const sessions = document.querySelector(".work-sessions") as HTMLElement;
    const groups = [...sessions.querySelectorAll("[data-task-group]")];
    expect(groups.map((group) => group.getAttribute("data-task-group"))).toEqual(["#1349", "#12", ""]);
    expect(groups.map((group) => group.querySelector("[data-task-title]")?.textContent)).toEqual(["#1349", "#12", "Без задачи"]);
    const batches = [...groups[0]!.querySelectorAll("[data-batch-group]")].map((batch) => batch.getAttribute("data-batch-group"));
    expect(batches).toEqual(["batch-new", "batch-old"]);
    // Like the TUI, a batch is one header line: task · batch · its creation without the year.
    expect(groups[0]!.querySelector('[data-batch-group="batch-new"] [data-batch-title]')!.textContent).toBe("#1349 · batch-new · 20-11 10:00");
    const order = [...sessions.querySelectorAll(".work-row")].map((item) => item.getAttribute("data-dispatch"));
    expect(order).toEqual(["dispatch-a", "dispatch-b", "dispatch-c", "dispatch-d", "dispatch-e"]);
  });

  test("only a dispatch of an open batch waits for a decision", () => {
    const reported = { ...ROSTER[0], state: "reported" };

    for (const batch_state of ["completed", "not-required", "abandoned", "deleting"]) {
      expect(sessionStatus({ ...reported, batch_state })).toBe("other");
    }
    expect(sessionStatus(reported)).toBe("awaiting");
    expect(sessionStatus({ ...ROSTER[0], state: "approved", batch_state: "awaiting-approval" })).toBe("awaiting");
  });

  test("a running session shows its start and age, a finished one its end and how long it ran", () => {
    const finished = {
      ...ROSTER[1],
      state: "reported",
      started_at: "2026-11-05T10:05:00+00:00",
      last_event_at: "2026-11-05T10:17:00+00:00",
      silent: false,
    };

    renderActivity([ROSTER[0], finished]);

    const row = (id: string) => document.querySelector(`.work-row[data-dispatch="${id}"]`) as HTMLElement;
    expect(row("dispatch-dev").querySelector(".work-moment")!.textContent).toBe("05-11 10:00");
    expect(row("dispatch-dev").querySelector(".work-time")!.textContent).not.toContain("шёл");
    expect(row("dispatch-rev").querySelector(".work-moment")!.textContent).toBe("05-11 10:17");
    expect(row("dispatch-rev").querySelector(".work-time")!.textContent).toBe("шёл 12 мин");
    act(() => fireEvent.click(row("dispatch-rev")));
    expect(document.querySelector("#work-route .work-task-meta")!.textContent).toContain("шёл 12 мин");
  });

  test("a dispatch of an abandoned batch is not shown as running", () => {
    const abandoned = { ...ROSTER[0], state: "abandoned", batch_state: "abandoned" };

    renderActivity([abandoned]);

    expect(sessionStatus(abandoned)).not.toBe("running");
    const status = document.querySelector('.work-row[data-dispatch="dispatch-dev"] .work-status') as HTMLElement;
    expect(status.textContent).not.toContain("Выполняется");
  });

  test("the session route carries role icons and localized step labels; the batch chronology is a tab", () => {
    const { socket } = renderActivity();
    const route = document.querySelector("#work-route")!;
    expect([...route.querySelectorAll(".work-flow-icon [data-icon]")].map((icon) => icon.getAttribute("data-icon"))).toEqual([
      "architect",
      "developer",
      "review",
      "qa",
      "branch",
      "pr",
    ]);
    expect(route.querySelector('[data-step="Developer"] small')!.textContent).toBe("Выполняется");
    sessionTab("Хронология batch");
    const ask = socket.request("reports.timeline");
    expect(ask).toMatchObject({ batch_id: "batch-885" });
    act(() => socket.reply(screenPage(ask.id, "reports.timeline", JSON.stringify(TIMELINE))));
    const events = document.querySelector("#work-events") as HTMLElement;
    expect(events.getAttribute("role")).toBe("region");
    const first = events.querySelector(".work-event") as HTMLElement;
    expect(first.querySelector(".work-event-text")!.textContent).toBe(TIMELINE.events.at(-1)!.text);
    expect(events.querySelector('[data-kind="report"] .work-event-head')!.textContent).toContain(" · отчёт");
  });

  test("statistics count the observed events of the last hour by type", () => {
    renderActivity();
    act(() => fireEvent.click(within(document.querySelector("#work-tabs") as HTMLElement).getByRole("tab", { name: "Статистика" })));
    const types = document.querySelector("#work-event-types") as HTMLElement;
    expect(types.textContent).toContain("за час");
    expect(document.querySelector("#work-rate svg")).not.toBeNull();
  });

  test("the session tabs never show thinking, tool inputs or raw JSON", () => {
    const { socket } = renderActivity();
    answerSteps(socket, [{ kind: "output", text: "visible", thinking: "THINK-SECRET", input: { path: "INPUT-SECRET" } }]);
    const chat = document.querySelector("#work-chat")!.textContent ?? "";
    sessionTab("События");
    for (const text of [chat, list().textContent ?? ""]) {
      expect(text).toContain("visible");
      expect(text).not.toContain("THINK-SECRET");
      expect(text).not.toContain("INPUT-SECRET");
      expect(text).not.toMatch(/[{}]/);
    }
  });

  test("a dispatch row selects the session whose steps the tabs read", () => {
    const { socket } = renderActivity();
    answerSteps(socket, DIALOGUE);
    act(() => fireEvent.click(screen.getByRole("button", { name: /dispatch-rev/ })));
    expect(screen.getByRole("button", { name: /dispatch-rev/ }).getAttribute("aria-pressed")).toBe("true");
    // A new session starts empty and reads its own log from the start.
    expect(socket.request("worker.steps")).toMatchObject({ dispatch_id: "dispatch-rev", offset: 0 });
    expect(document.querySelector("#work-chat")).toBeNull();
    answerSteps(socket, [{ kind: "log", text: "Проверяю тесты" }], { source: "plain", structure: "unavailable" });
    expect(document.querySelector("#work-chat .chat-note span")!.textContent).toBe("Проверяю тесты");
    expect(within(sessionTabs()).getByText("Структура недоступна: показан хвост обычного лога worker.")).toBeTruthy();
    const select = screen.getByRole("combobox", { name: "Фильтр по роли" }) as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(["", "developer", "review"]);
  });

  test("a page with more steps is followed at once from its offset; an error names its code", () => {
    const { socket } = renderActivity();
    answerSteps(socket, [{ kind: "output", text: "first" }], { more: true, offset: 40 });
    expect(socket.request("worker.steps")).toMatchObject({ dispatch_id: "dispatch-dev", offset: 40 });
    answerSteps(socket, [{ kind: "output", text: "second" }]);
    expect([...document.querySelectorAll("#work-chat .chat-bubble")].map((item) => item.textContent)).toEqual(["first", "second"]);
    const ask = socket.request("worker.steps");
    act(() => fireEvent.click(screen.getByRole("button", { name: /dispatch-rev/ })));
    const next = socket.request("worker.steps");
    expect(next.id).not.toBe(ask.id);
    act(() => socket.reply({ v: 1, id: next.id, type: "worker.steps", ok: false, error: { code: "not_found", message: "" } }));
    expect(within(sessionTabs()).getByText("Шаги worker недоступны: not_found")).toBeTruthy();
  });

  test("the events tab is a timeline: a head of number, kind and tool over the text, with a kind filter", () => {
    const { socket } = renderActivity();
    answerSteps(socket, DIALOGUE);
    sessionTab("События");
    expect(list().getAttribute("role")).toBe("region");
    expect(list().tabIndex).toBe(0);
    // A tool call holds what the tool returned, so it never reads as one word.
    expect(rows()).toEqual(["Смотрю тесты", "line 1\nline 2", "boom", "Готово"]);
    expect(heads()).toEqual(["1 · вывод", "2 · инструмент · Read", "3 · ошибка", "4 · итог"]);
    const filter = within(sessionTabs()).getByRole("combobox", { name: "Фильтр событий" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.textContent)).toEqual(["Все события", "Вывод", "Инструменты", "Ошибки", "Разрешения"]);
    act(() => fireEvent.change(filter, { target: { value: "tool" } }));
    expect(heads()).toEqual(["1 · инструмент · Read"]);
    act(() => fireEvent.change(filter, { target: { value: "error" } }));
    expect(rows()).toEqual(["boom"]);
    // The head names each kind, so the tab needs no legend.
    expect(sessionTabs().querySelector(".work-legend")).toBeNull();
  });

  test("the access tab shows the launch facts and the environment checks of worker.context", () => {
    const { socket } = renderActivity();
    sessionTab("Доступы");
    const ask = socket.request("worker.context");
    expect(ask).toMatchObject({ dispatch_id: "dispatch-dev" });
    expect(ask).not.toHaveProperty("offset");
    const context = {
      dispatch_id: "dispatch-dev",
      role: "developer",
      runtime: "claude",
      model: "claude-opus-5-5",
      effort: "high",
      access_mode: "container",
      runtime_session_id: "",
      snapshot_commit: "0123456789ab",
      worktree: "issue-885-x",
      failure_kind: "",
      failure_error: "",
      readiness: [
        { name: "Checkout", state: "ok" },
        { name: "Git metadata", state: "skipped" },
        { name: "Ledger / inbox", state: "skipped" },
        { name: "Self-report", state: "fail" },
      ],
    };
    act(() => socket.reply({ v: 1, id: ask.id, type: "worker.context", ok: true, context }));
    const access = document.querySelector("#work-access") as HTMLElement;
    const facts = [...access.querySelectorAll(".work-access-facts > div")].map((row) => [
      row.querySelector("dt")!.textContent,
      row.querySelector("dd")!.textContent,
    ]);
    expect(facts).toEqual([
      ["Dispatch", "dispatch-dev"],
      ["Роль", "Developer"],
      ["Runtime", "Claude Code"],
      ["Модель", "claude-opus-5-5"],
      ["Усилие", "high"],
      ["Запуск", "container"],
      ["Сессия", "не наблюдалась"],
      ["Snapshot", "0123456789ab"],
      ["Worktree", "issue-885-x"],
    ]);
    expect([...access.querySelectorAll(".work-readiness li")].map((item) => item.getAttribute("data-state"))).toEqual([
      "ok",
      "skipped",
      "skipped",
      "fail",
    ]);
  });

  test("a reset roster empties the tabs and the English labels translate them", () => {
    const { socket, id } = renderActivity();
    answerSteps(socket, DIALOGUE);
    act(() => fireEvent.click(screen.getByRole("button", { name: "EN · Английский язык" })));
    expect(within(sessionTabs()).getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Session",
      "Events",
      "Batch timeline",
      "Execution",
      "Access",
    ]);
    sessionTab("Events");
    expect(heads()[1]).toBe("2 · tool · Read");
    act(() => socket.reply(rosterReply(id, true, [])));
    expect(within(sessionTabs()).getByText("Select a session on the left.")).toBeTruthy();
  });

  test("sessions are one filter row and all of them in roster order, without a limit", () => {
    const { socket, id } = renderActivity();
    // The server's roster order: tickets by descending number; the list keeps it.
    const many = Array.from({ length: 7 }, (_, index) => ({
      ...ROSTER[0],
      dispatch_id: `dispatch-${index}`,
      batch_id: `batch-${900 + index}`,
      ticket: `#${900 + index}`,
      last_event_at: `2026-11-05T10:${String(10 + index).padStart(2, "0")}:00+00:00`,
    })).reverse();
    act(() => socket.reply(rosterReply(id, true, many)));
    const sessions = document.querySelector(".work-sessions") as HTMLElement;
    const shown = () => [...sessions.querySelectorAll(".work-row")].map((row) => row.getAttribute("data-dispatch"));
    expect(shown()).toEqual(["dispatch-6", "dispatch-5", "dispatch-4", "dispatch-3", "dispatch-2", "dispatch-1", "dispatch-0"]);
    expect(sessions.querySelector(".panel-head .small")?.textContent).toBe("7 из 7");
    expect(within(sessions).queryByRole("button", { name: "Все сессии" })).toBeNull();
    const filters = sessions.querySelector(".work-filters") as HTMLElement;
    expect(filters.querySelectorAll("select")).toHaveLength(2);
    expect(filters.querySelector(".chips")).not.toBeNull();
    expect(within(sessions).queryByRole("button", { name: /Показать/ })).toBeNull();
  });

  test("the session route keeps only its step diagram", () => {
    renderActivity();
    const route = document.querySelector("#work-route") as HTMLElement;
    expect(route.querySelector(".work-flow")).not.toBeNull();
    expect(route.querySelector(".work-route-actions")).toBeNull();
    expect(route.querySelector(".work-current")).toBeNull();
    expect(route.querySelectorAll("a")).toHaveLength(0);
  });

  test("the batch chronology is compact rows inside a scroll region, newest first", () => {
    const { socket } = renderActivity();
    sessionTab("Хронология batch");
    const ask = socket.request("reports.timeline");
    const events = Array.from({ length: 14 }, (_, index) => ({ at: `2026-11-08T09:${String(10 + index)}:00+00:00`, kind: "state", role: null, text: `event ${index}` }));
    act(() => socket.reply(screenPage(ask.id, "reports.timeline", JSON.stringify({ ...TIMELINE, events }))));
    const shown = [...document.querySelectorAll("#work-events .work-event .work-event-text")].map((item) => item.textContent);
    expect(shown).toEqual(Array.from({ length: 14 }, (_, index) => `event ${13 - index}`));
    expect(document.querySelector("#work-events")?.getAttribute("role")).toBe("region");
  });

  test("the timeline has the time axis on top, the total and the last event at the side and the wait legend", () => {
    const { socket } = renderActivity();
    const ask = socket.request("orchestration.snapshot");
    act(() => socket.reply(screenPage(ask.id, "orchestration.snapshot", JSON.stringify(ORCH))));
    act(() => fireEvent.click(within(document.querySelector("#work-tabs") as HTMLElement).getByRole("tab", { name: "Таймлайн" })));
    const gantt = document.querySelector("#work-timeline .work-gantt") as HTMLElement;
    expect(gantt.firstElementChild?.classList.contains("work-gantt-axis")).toBe(true);
    const ticks = [...gantt.querySelectorAll(".work-gantt-ticks span")].map((tick) => tick.textContent);
    expect(ticks[0]).toMatch(/^0(м|ч)$/);
    const row = gantt.querySelector(".work-gantt-row") as HTMLElement;
    expect(row.querySelector(".work-gantt-name small")?.textContent).not.toMatch(/\d+[hm]\b/);
    expect(row.querySelector(".work-gantt-last")?.textContent).not.toBe("");
    expect(gantt.getAttribute("role")).toBe("region");
    expect([...document.querySelectorAll("#work-timeline .orch-legend span")].map((item) => item.textContent)).toEqual(["готово", "активно", "ожидание", "блок"]);
    // The task filter keeps one ticket's batches, and the axis follows the rows that stay (#1388).
    expect(gantt.querySelectorAll(".work-gantt-row")).toHaveLength(3);
    const filter = within(document.querySelector("#work-timeline") as HTMLElement).getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.value)).toEqual(["", "#888", "#887", "#886"]);
    act(() => fireEvent.change(filter, { target: { value: "#887" } }));
    expect([...document.querySelectorAll("#work-timeline .work-gantt-name b")].map((name) => name.textContent)).toEqual(["#887"]);
  });

  test("the statistics axis reads 0м … 60м like the mockup, the last label anchored at the end", () => {
    renderActivity();
    act(() => fireEvent.click(within(document.querySelector("#work-tabs") as HTMLElement).getByRole("tab", { name: "Статистика" })));
    const labels = [...document.querySelectorAll("#work-rate text.work-rate-axis")].filter((label) => label.getAttribute("text-anchor") !== "end" || /м$/.test(label.textContent ?? ""));
    const minutes = labels.map((label) => label.textContent).filter((text) => /м$/.test(text ?? ""));
    expect(minutes).toEqual(["0м", "15м", "30м", "45м", "60м"]);
    expect(labels.find((label) => label.textContent === "60м")?.getAttribute("text-anchor")).toBe("end");
  });
});

describe("the session tabs of a long or supervised session", () => {
  beforeEach(() => FakeSocket.reset());

  test("a long session keeps its newest 500 steps", () => {
    const { socket } = renderActivity();
    const many = Array.from({ length: 600 }, (_, index) => ({ kind: "output", text: `bulk ${index}` }));
    answerSteps(socket, many);
    sessionTab("События");
    expect(list().querySelectorAll(".work-event")).toHaveLength(500);
    expect(rows()[0]).toBe("bulk 100");
    expect(within(sessionTabs()).getByText("500 из 500")).toBeTruthy();
  });

  test("live activity of #1296: a container's execution in its tab and QA stages in the events", () => {
    const execution = {
      kind: "container",
      state: "running",
      engine: "podman",
      image: "sha256:abc",
      container_id: "abcdef1234567890",
      deadline: "2026-11-05T11:00:00+00:00",
      observed_at: "2026-11-05T10:20:00+00:00",
      exit_code: null,
      stopped_by: "",
      oom_killed: null,
      teardown: "",
      stderr_tail: ["Error: model unavailable"],
    };
    const [dev, rev] = ROSTER;
    const publish = { ...dev!, dispatch_id: "dispatch-pub", purpose: "publish", state: "reported" };
    const { socket } = renderActivity([{ ...dev!, execution }, rev!, publish]);
    const route = document.querySelector("#work-route")!;
    expect(route.querySelector('[data-step="Developer"] small')!.textContent).toBe("Выполняется");
    expect(route.querySelector('[data-step="Publish"]')!.className).toContain("done");
    sessionTab("Выполнение");
    const panel = document.querySelector("#work-execution") as HTMLElement;
    expect(panel.textContent).toContain("podman");
    expect(panel.textContent).toContain("sha256:abc");
    expect(panel.textContent).toContain("abcdef123456");
    expect(panel.textContent).toContain("Error: model unavailable");
    answerSteps(socket, [
      { kind: "stage", text: "tests" },
      { kind: "stage-result", text: "tests: fail · exit 1 · 1.5 s" },
    ], { source: "stages" });
    sessionTab("События");
    expect([...list().querySelectorAll(".work-event")].map((row) => row.getAttribute("data-kind"))).toEqual(["stage", "stage-result"]);
  });

  test("a session the runtime does not observe says so in the execution tab", () => {
    renderActivity();
    sessionTab("Выполнение");
    expect(within(sessionTabs()).getByText(/Runtime не наблюдает это выполнение/)).toBeTruthy();
  });
});

describe("the trash icon of the sessions panel (#1355)", () => {
  beforeEach(() => FakeSocket.reset());

  const CLOSED = [
    { ...ROSTER[0], dispatch_id: "dispatch-old", batch_id: "batch-old", state: "reported", batch_state: "completed", batch_deletable: true },
    { ...ROSTER[1], dispatch_id: "dispatch-old-rev", batch_id: "batch-old", state: "reported", batch_state: "completed", batch_deletable: true },
  ];
  const trash = (kind: string, target: string) =>
    document.querySelector(`.work-trash[data-trash="${kind}"][data-target="${target}"]`) as HTMLButtonElement;
  const pickTask = (ticket: string) =>
    act(() => fireEvent.change(screen.getByRole("combobox", { name: "Выбрать задачу" }), { target: { value: ticket } }));

  test("is enabled on the task, batch and dispatch of a closed batch and disabled for a live batch", () => {
    renderActivity([...ROSTER, ...CLOSED]);
    // One trash per line: a batch line carries only its own, the task's sits beside the picked task.
    expect(trash("ticket", "#885")).toBeNull();
    expect(document.querySelectorAll('[data-batch-group="batch-old"] .work-head .work-trash')).toHaveLength(1);
    pickTask("#885");

    expect(trash("ticket", "#885").closest(".work-filters")).not.toBeNull();
    expect(trash("ticket", "#885").disabled).toBe(false);
    expect(trash("batch", "batch-old").disabled).toBe(false);
    expect(trash("dispatch", "dispatch-old").disabled).toBe(false);
    expect(trash("batch", "batch-885").disabled).toBe(true);
    expect(trash("dispatch", "dispatch-dev").disabled).toBe(true);
    expect(trash("dispatch", "dispatch-dev").title).toBe("Удалить можно только закрытый batch");
  });

  test("a task without a closed batch has its trash icon disabled", () => {
    renderActivity(ROSTER);
    pickTask("#885");

    expect(trash("ticket", "#885").disabled).toBe(true);
  });

  test("the confirmation lists the batch and its dispatches and runs batch mark-delete with the approval", () => {
    const { socket } = renderActivity([...ROSTER, ...CLOSED]);
    pickTask("#885");

    act(() => fireEvent.click(trash("ticket", "#885")));
    const dialog = document.querySelector("#mark-delete-confirm") as HTMLElement;
    const listed = [...dialog.querySelectorAll("[data-dispatch]")].map((item) => item.getAttribute("data-dispatch"));
    expect(listed).toEqual(["dispatch-old", "dispatch-old-rev"]);
    expect(dialog.querySelector('[data-batch="batch-old"]')).toBeTruthy();
    expect(dialog.querySelector("[data-mark-delete-skipped]")!.textContent).toContain("batch-885");
    const ok = dialog.querySelector("#mark-delete-ok") as HTMLButtonElement;
    expect(ok.disabled).toBe(true);
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-approver")!, { target: { value: "operator" } }));
    expect(ok.disabled).toBe(true);
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-reason")!, { target: { value: "closed work" } }));
    act(() => fireEvent.click(ok));

    const start = socket.request("job.start");
    expect(start).toMatchObject({
      command_id: "batch-mark-delete",
      confirmed: true,
      values: { ticket: "#885", approved_by: "operator", reason: "closed work" },
    });
    const values = start.values as Record<string, string>;
    expect(values.approved_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
    expect(Object.keys(values).sort()).toEqual(["approved_at", "approved_by", "reason", "ticket"]);

    act(() =>
      socket.reply(
        jobReply(start.id, "job.start", {
          id: "job-7",
          command_id: "batch-mark-delete",
          phase: "completed",
          done: true,
          returncode: 0,
          cursor: 1,
          output: [{ channel: "stdout", text: "marked\n" }],
        }),
      ),
    );
    expect(document.querySelector("#mark-delete-notice")!.getAttribute("data-kind")).toBe("ok");
  });

  test("a dispatch row sends the dispatch selector and a batch being deleted is labelled", () => {
    const deleting = { ...CLOSED[1], dispatch_id: "dispatch-left", batch_id: "batch-gone", batch_state: "deleting", batch_deletable: false };
    const { socket } = renderActivity([...CLOSED, deleting]);

    const title = document.querySelector('[data-batch-group="batch-gone"] [data-batch-title]') as HTMLElement;
    expect(title.querySelector("[data-batch-deleting]")!.textContent).toContain("Удаляется");
    const row = document.querySelector('.work-row[data-dispatch="dispatch-left"] .work-status') as HTMLElement;
    expect(row.querySelector("[data-icon]")!.getAttribute("data-icon")).toBe("trash");
    expect(trash("batch", "batch-gone").disabled).toBe(true);

    act(() => fireEvent.click(trash("dispatch", "dispatch-old")));
    const dialog = document.querySelector("#mark-delete-confirm") as HTMLElement;
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-approver")!, { target: { value: "operator" } }));
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-reason")!, { target: { value: "noise" } }));
    act(() => fireEvent.click(dialog.querySelector("#mark-delete-ok")!));

    expect(socket.request("job.start")).toMatchObject({ values: { dispatch: "dispatch-old" } });
  });

  const listedDispatches = () =>
    [...(document.querySelector("#mark-delete-confirm") as HTMLElement).querySelectorAll("[data-dispatch]")].map((item) =>
      item.getAttribute("data-dispatch"),
    );

  test("the batch confirmation lists every dispatch of a long batch", () => {
    const many = Array.from({ length: 7 }, (_, index) => ({
      ...CLOSED[0],
      dispatch_id: `dispatch-many-${index}`,
      started_at: `2026-11-05T10:0${index}:00+00:00`,
    }));
    renderActivity(many);
    expect(document.querySelectorAll(".work-row")).toHaveLength(7);

    act(() => fireEvent.click(trash("batch", "batch-old")));

    expect(listedDispatches()).toEqual(many.map((entry) => entry.dispatch_id));
  });

  test("the task confirmation lists the closed batches a role filter hides", () => {
    const other = { ...CLOSED[1], dispatch_id: "dispatch-other", batch_id: "batch-other" };
    renderActivity([ROSTER[0]!, CLOSED[0]!, other]);
    pickTask("#885");
    const role = document.querySelector('select[aria-label="Фильтр по роли"]') as HTMLSelectElement;
    act(() => fireEvent.change(role, { target: { value: ROSTER[0]!.role } }));
    expect(document.querySelector('[data-batch-group="batch-other"]')).toBeNull();

    act(() => fireEvent.click(trash("ticket", "#885")));

    expect(listedDispatches()).toEqual(["dispatch-old", "dispatch-other"]);
  });
});
