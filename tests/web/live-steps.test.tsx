import { act, cleanup, fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { roleIcon, roleName, sessionStatus } from "../../harness/console/frontend/src/steps/ActivityViews";
import {
  AGENT_STEP,
  CANCEL_REASON,
  CODEX_STEP,
  FakeSocket,
  jobReply,
  ORCHESTRATION_STEP,
  ROSTER,
  rosterReply,
  screenPage,
  stepsReply,
} from "./fake-socket";
import { renderAppRoute } from "./render-route";
import COMMITS from "./fixtures/batch-commits.json";
import MAP from "./fixtures/context-map.json";
import TIMELINE from "./fixtures/reports-timeline.json";
import ORCH from "./fixtures/orch-snapshot.json";

function renderActivity(dispatches: unknown = ROSTER, query = "") {
  const { socket } = renderAppRoute(`#/agent-activity${query}`);
  const id = socket.request("steps.subscribe").id;
  act(() => socket.reply(rosterReply(id, true, dispatches)));
  act(() => socket.reply(stepsReply(id, [ORCHESTRATION_STEP, AGENT_STEP, CODEX_STEP])));
  return { socket, id };
}

const list = () => document.querySelector("#work-steps") as HTMLElement;
// An event of the «События» rail: its text, and its head (number, kind, tool) apart.
const rows = () => [...list().querySelectorAll(".ds-aa-vtl-item")].map((row) => row.querySelector(".ds-aa-vtl-body")?.textContent);
const heads = () => [...list().querySelectorAll(".ds-aa-vtl-item")].map((row) => row.querySelector(".ds-aa-vtl-title")?.textContent);
const sessionTabs = () => document.querySelector("#work-session") as HTMLElement;
const tabNames = () =>
  within(sessionTabs())
    .getAllByRole("tab")
    .map((tab) => tab.querySelector(".ds-pipe-label")?.textContent);
const sessionTab = (name: string) =>
  act(() => fireEvent.click(within(sessionTabs()).getAllByRole("tab").find((tab) => tab.querySelector(".ds-pipe-label")?.textContent === name)!));
const badge = (name: string) =>
  within(sessionTabs())
    .getAllByRole("tab")
    .find((tab) => tab.querySelector(".ds-pipe-label")?.textContent === name)!
    .querySelector(".ds-pipe-badge")?.textContent ?? null;
const sessionRows = () => [...document.querySelectorAll("#work-list .ds-aa-row")].map((row) => row.getAttribute("data-dispatch"));
const row = (id: string) => document.querySelector(`.ds-aa-row[data-dispatch="${id}"]`) as HTMLElement;
const pageTab = (name: string) => act(() => fireEvent.click(within(document.querySelector("#work-tabs") as HTMLElement).getByRole("tab", { name: new RegExp(name) })));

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

const CONTEXT = {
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

/** The server answers the last `worker.context` read. */
function answerContext(socket: FakeSocket, context: Record<string, unknown> = {}) {
  const ask = socket.request("worker.context");
  act(() => socket.reply({ v: 1, id: ask.id, type: "worker.context", ok: true, context: { ...CONTEXT, dispatch_id: ask.dispatch_id, ...context } }));
  return ask;
}

/** The server answers the last screen read of `type` with `value`. */
function answerScreen(socket: FakeSocket, type: string, value: unknown) {
  const ask = socket.request(type);
  act(() => socket.reply(screenPage(ask.id, type, JSON.stringify(value))));
  return ask;
}

const failScreen = (socket: FakeSocket, type: string, code: string) => {
  const ask = socket.request(type);
  act(() => socket.reply({ v: 1, id: ask.id, type, ok: false, error: { code, message: "" } }));
  return ask;
};

const DIALOGUE: StepItem[] = [
  { kind: "output", text: "Смотрю тесты" },
  { kind: "tool", text: "Read" },
  { kind: "tool-result", text: "line 1\nline 2" },
  { kind: "error", text: "boom" },
  { kind: "result", text: "Готово" },
];

// A session of the batch the commit and map fixtures describe.
const BATCH_ONE = [
  { ...ROSTER[0], dispatch_id: "d-dev", batch_id: "batch-1", ticket: "#1", role: "developer", state: "reported", batch_state: "completed", branch: "feature/issue-1-x" },
  { ...ROSTER[1], dispatch_id: "d-review", batch_id: "batch-1", ticket: "#1", role: "code-review", state: "working", batch_state: "completed", branch: "feature/issue-1-x", last_event_at: "2026-11-05T10:01:00+00:00" },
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
    const quiet = { stream_reason: "in_process", heartbeat_at: "", self_report: null, checkpoints: [], checkpoint_count: 0 };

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
    const observation = { stream_reason: "future_reason", heartbeat_at: "", self_report: null, checkpoints: [], checkpoint_count: 0 };

    renderActivity([{ ...ROSTER[0], observation }, ROSTER[1]]);

    sessionTab("Выполнение");
    expect(within(document.querySelector("#work-observation") as HTMLElement).getByText("future_reason")).toBeTruthy();
  });

  test("shows no in-process panel for a worker with an event stream", () => {
    renderActivity();

    sessionTab("Выполнение");
    expect(document.querySelector("#work-observation")).toBeNull();
  });

  test("the session tab is a compact timeline: key events left-aligned by kind, sub-steps indented, ×N repeats collapsed", () => {
    const { socket } = renderActivity();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Ход работы");
    expect(socket.sent.filter((body) => body.type === "steps.subscribe")).toHaveLength(1);
    const ask = answerSteps(socket, [
      { kind: "check-result", text: "933 passed · 34 s" },
      { kind: "tool", text: "Read: /repo/wt/src/app.ts" },
      { kind: "tool", text: "Read: /repo/wt/src/app.ts" },
      { kind: "output", text: "Смотрю тесты" },
      { kind: "error", text: "boom" },
      { kind: "result", text: "Готово" },
    ]);
    answerContext(socket, { worktree: "/repo/wt" });
    expect(ask).toMatchObject({ dispatch_id: "dispatch-dev", offset: 0 });
    const chat = document.querySelector("#work-chat") as HTMLElement;
    expect(chat.getAttribute("role")).toBe("log");
    expect(chat.getAttribute("data-scroll")).toBe("text");
    const checkRow = chat.querySelector('.ds-aa-step[data-kind="check-result"]') as HTMLElement;
    expect(checkRow.getAttribute("data-key-event")).toBe("true");
    expect(checkRow.querySelector(".ds-aa-pin")!.className).toContain("ds-aa-pin-key");
    const tool = chat.querySelector('.ds-aa-step[data-kind="tool"]') as HTMLElement;
    expect(tool.getAttribute("data-key-event")).toBe("false");
    expect(tool.className).toContain("ds-aa-step-sub");
    expect(tool.querySelector(".ds-aa-verb")!.textContent).toBe("Read");
    expect(tool.querySelector(".ds-aa-arg")!.textContent).toBe("src/app.ts");
    expect(tool.querySelector(".ds-aa-repeat")!.textContent).toBe("×2");
    const err = chat.querySelector('.ds-aa-step[data-kind="error"]') as HTMLElement;
    expect(err.getAttribute("data-key-event")).toBe("true");
    expect((err.querySelector("details") as HTMLDetailsElement).open).toBe(true);
    const result = chat.querySelector('.ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(result.getAttribute("data-key-event")).toBe("true");
    expect(result.querySelector(".ds-aa-step-key-label")!.textContent).toBe("Отчёт · Developer");
    expect(result.querySelector(".ds-aa-report")).not.toBeNull();
    // Running session shows live footer.
    expect(document.querySelector("#work-live")!.textContent).toContain("Claude Code");
    const runtime = document.querySelector("#work-runtime") as HTMLElement;
    expect(runtime.getAttribute("data-source")).toBe("structured");
    expect(runtime.textContent).toBe("Claude Code");
  });

  test("an expanded agent message renders Markdown without raw HTML, and result hides raw report text", () => {
    const { socket } = renderActivity();
    answerSteps(socket, [
      { kind: "output", text: "Первая строка\nвторая `строка`" },
      { kind: "result", text: "RAW-REPORT-BODY-NEVER-SHOWN" },
    ]);
    const chat = document.querySelector("#work-chat") as HTMLElement;
    const details = chat.querySelector('.ds-aa-step[data-kind="output"] details') as HTMLDetailsElement;
    expect(details.open).toBe(false);
    const full = chat.querySelector('.ds-aa-step[data-kind="output"] .ds-aa-step-full') as HTMLElement;
    expect(full.querySelector("br")).not.toBeNull();
    expect(full.querySelector("code")!.textContent).toBe("строка");
    const outcome = chat.querySelector('.ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(outcome.textContent).not.toContain("RAW-REPORT-BODY-NEVER-SHOWN");
    expect(outcome.querySelector(".ds-aa-report")).not.toBeNull();
  });

  test("a tool result that is a unified diff marks its added, deleted and hunk lines", () => {
    const { socket } = renderActivity();
    answerSteps(socket, [
      { kind: "tool", text: "Edit" },
      { kind: "tool-result", text: "@@ -1,2 +1,2 @@\n-old\n+new\n ctx" },
    ]);
    const tool = document.querySelector('#work-chat .ds-aa-step[data-kind="tool"]') as HTMLElement;
    expect(tool.querySelector(".ds-aa-verb")!.className).toContain("ds-aa-verb-edit");
    expect([...tool.querySelectorAll(".ds-aa-cline")].map((line) => line.className.replace("ds-aa-cline ", ""))).toEqual([
      "ds-aa-cline-hunk",
      "ds-aa-cline-del",
      "ds-aa-cline-add",
      "ds-aa-cline-ctx",
    ]);
    expect(tool.querySelector(".ds-aa-add")!.textContent).toBe("+1");
    expect(tool.querySelector(".ds-aa-del")!.textContent).toBe("−1");
  });

  test("the page tabs, the status chips, the session route and the session tabs of the mockup", () => {
    renderActivity();
    const pageTabs = document.querySelector("#work-tabs") as HTMLElement;
    expect(within(pageTabs).getAllByRole("tab").map((tab) => tab.querySelector(".ds-pipe-label")?.textContent)).toEqual(["Обзор", "Таймлайн", "Статистика"]);
    expect(tabNames()).toEqual(["Сессия", "События", "Коммиты", "Repo Map", "Хронология batch", "Выполнение", "Доступы"]);
    expect(document.querySelector("#work-shown")!.textContent).toBe("2 из 2");
    const chips = document.querySelector("#work-status-chips") as HTMLElement;
    expect([...chips.querySelectorAll("button")].map((chip) => chip.textContent)).toEqual([
      "Все 2",
      "Выполняется 2",
      "Заблокировано 0",
      "Ждёт решения 0",
    ]);
    act(() => fireEvent.click(within(chips).getByRole("button", { name: "Заблокировано 0" })));
    expect(sessionRows()).toEqual([]);
    expect(document.querySelector("#work-list")!.textContent).toContain("Подходящих сессий нет.");
    act(() => fireEvent.click(within(chips).getByRole("button", { name: "Выполняется 2" })));
    expect(sessionRows()).toHaveLength(2);
    expect(document.querySelector("#work-session h2")!.textContent).toBe("#885 · Developer");
    const route = document.querySelector("#work-route") as HTMLElement;
    expect([...route.querySelectorAll("[data-step]")].map((node) => node.getAttribute("data-step"))).toEqual(["Architect", "Developer", "Review", "QA", "Publish", "PR"]);
    // The stage of the shown session is raised; the running stages carry the pulse.
    expect(route.querySelector('[aria-current="step"]')!.getAttribute("data-step")).toBe("Developer");
    expect(route.querySelector('[data-step="Developer"]')!.getAttribute("data-state")).toBe("current");
    expect(route.querySelector('[data-step="QA"]')!.getAttribute("data-state")).toBe("pending");
    expect(route.querySelectorAll("a")).toHaveLength(0);
    pageTab("Статистика");
    expect(document.querySelector("#work-stats")!.textContent).toContain("События в минуту");
    pageTab("Таймлайн");
    expect(document.querySelector("#work-timeline")).not.toBeNull();
  });

  test("sessions show role icons, runtimes and localized statuses; the ticket picker narrows them", () => {
    const { socket, id } = renderActivity();
    const other = { ...ROSTER[0], dispatch_id: "dispatch-qa-9", batch_id: "batch-901", ticket: "#901", role: "qa", state: "failed" };
    act(() => socket.reply(rosterReply(id, true, [other, ...ROSTER])));
    const sessions = document.querySelector("#work-sessions") as HTMLElement;
    const icons = [...sessions.querySelectorAll(".ds-aa-row .ds-aa-badge [data-icon]")].map((icon) => icon.getAttribute("data-icon"));
    // The roster order: the task #901 first, then #885 with its dispatches in pipeline order.
    expect(icons).toEqual(["qa", "developer", "review"]);
    // The status is an icon; its label stays for assistive technology.
    const statuses = [...sessions.querySelectorAll(".ds-aa-row .ds-aa-st")].map((status) => status.textContent?.trim());
    expect(statuses).toEqual(["Заблокировано", "Выполняется", "Выполняется"]);
    expect(row("dispatch-rev").querySelector(".ds-aa-dur.ds-aa-silent")!.textContent).toContain("тишина");
    // Each row names the runtime the dispatch record resolved and the kind of its log.
    expect(row("dispatch-rev").querySelector('[data-runtime="codex"]')!.textContent).toBe("Codex");
    expect(row("dispatch-rev").querySelector(".ds-aa-row-sub")!.textContent).toContain("лог");
    expect(row("dispatch-dev").querySelector(".ds-aa-row-sub")!.textContent).toContain("структура");
    expect(sessions.textContent).not.toContain("working");
    const picker = screen.getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...picker.options].map((option) => option.value)).toEqual(["", "#901", "#885"]);
    act(() => fireEvent.change(picker, { target: { value: "#901" } }));
    expect(sessionRows()).toEqual(["dispatch-qa-9"]);
    expect(document.querySelector("#work-session h2")!.textContent).toBe("#901 · QA");
  });

  test("every row counts the commits its dispatch made from the roster, before any branch is read", () => {
    const { socket, id } = renderActivity();
    const other = { ...ROSTER[0], dispatch_id: "dispatch-dev-9", batch_id: "batch-901", ticket: "#901", commits: null };
    act(() => socket.reply(rosterReply(id, true, [other, ...ROSTER])));
    expect(row("dispatch-dev").querySelector("[data-commits]")!.textContent).toBe("⎇ 2");
    // Nothing for a dispatch without commits or not counted yet.
    expect(row("dispatch-rev").querySelector("[data-commits]")).toBeNull();
    expect(row("dispatch-dev-9").querySelector("[data-commits]")).toBeNull();
    // A count that is not a whole number of commits drops the roster.
    act(() => socket.reply(rosterReply(id, true, [{ ...ROSTER[0], commits: -1 }])));
    act(() => socket.reply(rosterReply(id, true, [{ ...ROSTER[0], commits: "2" }])));
    expect(sessionRows()).toEqual(["dispatch-dev-9", "dispatch-dev", "dispatch-rev"]);
  });

  test("the shown session's row is marked even before a row is picked", () => {
    renderActivity();
    expect(row("dispatch-dev").getAttribute("aria-current")).toBe("true");
    expect(row("dispatch-dev").getAttribute("aria-pressed")).toBe("false");
    expect(row("dispatch-rev").getAttribute("aria-current")).toBeNull();
  });

  test("?batch= from an Orchestration card shows only that batch's dispatches until the chip is reset", () => {
    const other = { ...ROSTER[0], dispatch_id: "dispatch-qa-9", batch_id: "batch-901", ticket: "#901", role: "qa", state: "failed" };
    renderActivity([other, ...ROSTER], "?batch=batch-901");
    expect(sessionRows()).toEqual(["dispatch-qa-9"]);
    const chip = document.querySelector("#work-batch-chip") as HTMLElement;
    expect(chip.textContent).toContain("batch-901");
    act(() => fireEvent.click(within(chip).getByRole("button")));
    expect(document.querySelector("#work-batch-chip")).toBeNull();
    expect(sessionRows().length).toBe(1 + ROSTER.length);
  });

  test("sessions are grouped by task and batch in the roster order, without sorting", () => {
    const entry = (dispatch_id: string, batch_id: string, ticket: string, batch_created_at: string, last_event_at: string) => ({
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
      entry("dispatch-a", "batch-new", "#1349", "2026-11-20T10:00:00+00:00", "2026-11-01T10:00:00+00:00"),
      entry("dispatch-b", "batch-new", "#1349", "2026-11-20T10:00:00+00:00", "2026-11-30T10:00:00+00:00"),
      entry("dispatch-c", "batch-old", "#1349", "2026-11-02T10:00:00+00:00", "2026-11-29T10:00:00+00:00"),
      entry("dispatch-d", "batch-12", "#12", "2026-11-25T10:00:00+00:00", "2026-12-01T10:00:00+00:00"),
      entry("dispatch-e", "batch-none", "", "", ""),
    ];

    renderActivity(roster);

    const groups = [...document.querySelectorAll("#work-list [data-task-group]")];
    expect(groups.map((group) => group.getAttribute("data-task-group"))).toEqual(["#1349", "#12", ""]);
    expect(groups.map((group) => group.querySelector("[data-task-title]")?.textContent)).toEqual(["#1349", "#12", "Без задачи"]);
    const batches = [...groups[0]!.querySelectorAll("[data-batch-group]")].map((batch) => batch.getAttribute("data-batch-group"));
    expect(batches).toEqual(["batch-new", "batch-old"]);
    // A batch is one header line: task, batch and its creation without the year.
    expect(groups[0]!.querySelector('[data-batch-group="batch-new"] [data-batch-title]')!.textContent).toBe("#1349batch-new · 20-11 10:00");
    expect(sessionRows()).toEqual(["dispatch-a", "dispatch-b", "dispatch-c", "dispatch-d", "dispatch-e"]);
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
    const finished = { ...ROSTER[1], state: "reported", started_at: "2026-11-05T10:05:00+00:00", last_event_at: "2026-11-05T10:17:00+00:00", silent: false };

    renderActivity([ROSTER[0], finished]);

    expect(row("dispatch-dev").querySelector(".ds-aa-at")!.textContent).toBe("05-11 10:00");
    expect(row("dispatch-dev").querySelector(".ds-aa-dur")!.textContent).not.toContain("шёл");
    expect(row("dispatch-rev").querySelector(".ds-aa-at")!.textContent).toBe("05-11 10:17");
    expect(row("dispatch-rev").querySelector(".ds-aa-dur")!.textContent).toBe("шёл 12 мин");
    act(() => fireEvent.click(row("dispatch-rev")));
    expect(document.querySelector("#work-time")!.textContent).toContain("шёл 12 мин");
    expect(document.querySelector("#work-time")!.textContent).toContain("старт 05-11 10:05");
  });

  test("a dispatch of an abandoned batch is not shown as running", () => {
    const abandoned = { ...ROSTER[0], state: "abandoned", batch_state: "abandoned" };

    renderActivity([abandoned]);

    expect(sessionStatus(abandoned)).not.toBe("running");
    expect(row("dispatch-dev").querySelector(".ds-aa-st")!.textContent).not.toContain("Выполняется");
  });

  test("the session reads one request after another, so the connection never holds a fifth", () => {
    const { socket } = renderActivity();
    const asked = (type: string) => socket.sent.some((body) => body.type === type);
    // The decisions panel waits for the ledger read.
    expect(asked("decisions.snapshot")).toBe(false);
    answerScreen(socket, "orchestration.snapshot", ORCH);
    expect(asked("decisions.snapshot")).toBe(true);
    expect(asked("worker.context")).toBe(false);
    answerSteps(socket, DIALOGUE);
    expect(asked("worker.context")).toBe(true);
    expect(asked("batch.commits")).toBe(false);
    answerContext(socket);
    expect(socket.request("batch.commits")).toMatchObject({ batch: "batch-885" });
    expect(asked("context_package.map")).toBe(false);
    failScreen(socket, "batch.commits", "not_found");
    expect(socket.request("context_package.map")).toMatchObject({ batch: "batch-885", dispatch_id: "dispatch-dev" });
    expect(asked("reports.timeline")).toBe(false);
    failScreen(socket, "context_package.map", "not_found");
    expect(socket.request("reports.timeline")).toMatchObject({ batch_id: "batch-885" });
    expect(asked("reports.report")).toBe(false);
    failScreen(socket, "reports.timeline", "not_found");
    expect(socket.request("reports.report")).toMatchObject({ dispatch_id: "dispatch-dev" });
    // The command panel of the batch deletion mounts with the first marking only.
    expect(socket.sent.some((body) => body.type === "job.catalog" && body.section === "agent-activity")).toBe(false);
  });

  test("renders result step heading Отчёт and unified structured report after timeline settles", () => {
    const arch = { ...ROSTER[0], dispatch_id: "dispatch-arch", role: "architect", state: "reported" };
    const { socket } = renderActivity([arch]);
    answerSteps(socket, [{ kind: "result", text: "Raw summary" }]);
    const step = document.querySelector('#work-chat .ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(step.querySelector(".ds-aa-step-key-label")!.textContent).toBe("Отчёт · Architect");
    expect(step.querySelector(".ds-aa-pin")!.className).toContain("ds-aa-pin-key");
    answerContext(socket);
    failScreen(socket, "batch.commits", "not_found");
    failScreen(socket, "context_package.map", "not_found");
    failScreen(socket, "reports.timeline", "not_found");
    answerScreen(socket, "reports.report", {
      role: "architect",
      commit_plan: [{ id: "c1", summary: "Plan item", covers: [1], expected_paths: ["a.ts"] }],
      risks: { status: "none", details: "" },
      output: "## Вывод\nГотово.",
    });
    expect(step.querySelector('[data-report-section="summary"]')).not.toBeNull();
    expect((step.querySelector('details[data-commit-plan="true"]') as HTMLDetailsElement).open).toBe(false);
    expect(step.querySelector('details[data-report-section="boundaries"]')).not.toBeNull();
    expect(step.querySelector('details[data-report-section="risks"]')).not.toBeNull();
    expect(step.querySelector('details[data-report-section="checks"]')).not.toBeNull();
    expect(step.textContent).not.toContain("Raw summary");
  });

  test("refreshes the report and switches status icon to Выполнено over WebSocket when a role finishes and is decided", () => {
    const working = { ...ROSTER[0], dispatch_id: "dispatch-dev-live", role: "developer", state: "working", decision: null };
    const { socket, id } = renderActivity([working]);
    answerSteps(socket, [{ kind: "tool", text: "read_file: src/a.ts" }]);
    answerContext(socket);
    failScreen(socket, "batch.commits", "not_found");
    failScreen(socket, "context_package.map", "not_found");
    failScreen(socket, "reports.timeline", "not_found");
    failScreen(socket, "reports.report", "not_found");
    expect(row("dispatch-dev-live").querySelector(".ds-aa-st [data-icon]")!.getAttribute("data-icon")).toBe("play");

    // Role finishes and receives an accepted decision over the steps.subscribe roster.
    const decided = { ...working, state: "reported", decision: "accept" };
    act(() => socket.reply(rosterReply(id, false, [decided])));
    expect(sessionStatus(decided)).toBe("other");
    const statusBadge = row("dispatch-dev-live").querySelector(".ds-aa-st") as HTMLElement;
    expect(statusBadge.className).toContain("ds-aa-tone-ok");
    expect(statusBadge.querySelector("[data-icon]")!.getAttribute("data-icon")).toBe("completed");
    expect(statusBadge.textContent?.trim()).toBe("Выполнено");

    // The session automatically re-runs commits -> map -> timeline -> report without manual Refresh.
    failScreen(socket, "batch.commits", "not_found");
    failScreen(socket, "context_package.map", "not_found");
    failScreen(socket, "reports.timeline", "not_found");
    answerScreen(socket, "reports.report", {
      role: "developer",
      outcome: "completed",
      checks_run: [{ command: "make lint", result: "pass", evidence: "ok", duration_seconds: 2.5 }],
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      next_coordinator_action: "Hand to Review.",
    });
    const step = document.querySelector('#work-chat .ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(step).not.toBeNull();
    expect(step.querySelector('[data-report-section="summary"]')!.textContent).toContain("Hand to Review.");
  });

  test("renders structured QA report even when worker.steps has no result step (e.g. qa_on_host)", () => {
    const qa = { ...ROSTER[0], dispatch_id: "dispatch-qa-host", role: "qa", state: "reported" };
    const { socket } = renderActivity([qa]);
    answerSteps(socket, [], { source: "none", structure: "unavailable", state: "unavailable", reason: "qa_on_host" });
    answerContext(socket);
    failScreen(socket, "batch.commits", "not_found");
    failScreen(socket, "context_package.map", "not_found");
    failScreen(socket, "reports.timeline", "not_found");
    answerScreen(socket, "reports.report", {
      role: "qa",
      outcome: "completed",
      checks_run: [{ command: "make lint", result: "pass", evidence: "ok", duration_seconds: 3.1 }],
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      next_coordinator_action: "Publish PR.",
    });
    const step = document.querySelector('#work-chat .ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(step).not.toBeNull();
    expect(step.querySelector(".ds-aa-step-key-label")!.textContent).toBe("Отчёт · QA");
    expect(step.querySelector('[data-report-section="summary"]')!.textContent).toContain("Publish PR.");
    expect(step.querySelector('details[data-report-section="checks"]')!.textContent).toContain("3.1 с");
  });

  test("«Обновить» reads the ledger again and re-runs the session reads in order", () => {
    const { socket } = renderActivity();
    answerSteps(socket, DIALOGUE);
    answerContext(socket);
    answerScreen(socket, "batch.commits", COMMITS);
    answerScreen(socket, "context_package.map", MAP);
    answerScreen(socket, "reports.timeline", TIMELINE);
    const count = (type: string) => socket.sent.filter((body) => body.type === type).length;
    const before = { ledger: count("orchestration.snapshot"), commits: count("batch.commits"), map: count("context_package.map") };
    act(() => fireEvent.click(document.querySelector("#work-refresh")!));
    expect(count("orchestration.snapshot")).toBe(before.ledger + 1);
    expect(count("batch.commits")).toBe(before.commits + 1);
    expect(count("context_package.map")).toBe(before.map);
    // The last good values stay while the reads run.
    expect(badge("Коммиты")).toBe("3");
    answerScreen(socket, "batch.commits", COMMITS);
    expect(count("context_package.map")).toBe(before.map + 1);
  });

  test("the PR stage is done only for a PR the tracker found; a missing or unknown one is not started", () => {
    const { socket } = renderActivity();
    const withPr = (pr_state: string) => ({
      ...ORCH,
      ledger: { ...ORCH.ledger, batches: [{ ...ORCH.ledger.batches[0], batch_id: "batch-885", pr_state }] },
    });
    const pr = () => document.querySelector('#work-route [data-step="PR"]') as HTMLElement;
    answerScreen(socket, "orchestration.snapshot", withPr("unknown"));
    expect([pr().getAttribute("data-state"), pr().querySelector(".ds-sr")!.textContent]).toEqual(["pending", " · Не начат"]);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Обновить" })));
    answerScreen(socket, "orchestration.snapshot", withPr("missing"));
    expect([pr().getAttribute("data-state"), pr().querySelector(".ds-sr")!.textContent]).toEqual(["pending", " · Не открыт"]);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Обновить" })));
    answerScreen(socket, "orchestration.snapshot", withPr("found"));
    expect([pr().getAttribute("data-state"), pr().querySelector(".ds-sr")!.textContent]).toEqual(["done", " · Открыт"]);
  });

  test("the session route names each stage's state; the batch chronology is a tab, newest first", () => {
    const { socket } = renderActivity();
    const route = document.querySelector("#work-route")!;
    expect(route.querySelector('[data-step="Developer"] .ds-sr')!.textContent).toBe(" · Выполняется");
    answerSteps(socket, DIALOGUE);
    answerContext(socket);
    failScreen(socket, "batch.commits", "not_found");
    failScreen(socket, "context_package.map", "not_found");
    const ask = socket.request("reports.timeline");
    const events = Array.from({ length: 14 }, (_, index) => ({ at: `2026-11-08T09:${String(10 + index)}:00+00:00`, kind: "state", role: null, text: `event ${index}` }));
    act(() => socket.reply(screenPage(ask.id, "reports.timeline", JSON.stringify({ ...TIMELINE, events }))));
    expect(badge("Хронология batch")).toBe("14");
    sessionTab("Хронология batch");
    const shown = [...document.querySelectorAll("#work-events .ds-aa-vtl-body")].map((item) => item.textContent);
    expect(shown).toEqual(Array.from({ length: 14 }, (_, index) => `event ${13 - index}`));
    expect(document.querySelector("#work-events")?.getAttribute("role")).toBe("region");
  });

  test("statistics count the observed events of the last hour by type, with an axis of 0м … 60м", () => {
    renderActivity();
    pageTab("Статистика");
    expect(document.querySelector("#work-event-types")!.textContent).toContain("за час");
    expect(document.querySelector("#work-rate svg")).not.toBeNull();
    const minutes = [...document.querySelectorAll("#work-rate text.ds-aa-rate-axis")].filter((label) => /м$/.test(label.textContent ?? ""));
    expect(minutes.map((label) => label.textContent)).toEqual(["0м", "15м", "30м", "45м", "60м"]);
    expect(minutes.at(-1)!.getAttribute("text-anchor")).toBe("end");
    // The runtimes of the roster are counted beside the event types.
    expect(document.querySelector("#work-event-types")!.textContent).toContain("Codex");
  });

  test("statistics name why roles ran again from the ledger analytics", () => {
    const { socket } = renderActivity();
    const analytics = { ...ORCH.analytics, quality: { ...ORCH.analytics.quality, returns_by_role: { review: 2 }, qa_attempts_failed: 1 } };
    answerScreen(socket, "orchestration.snapshot", { ...ORCH, analytics });
    pageTab("Статистика");
    expect(document.querySelector("#work-retry-reasons")!.textContent).toBe("Причины повтора: возврат от Review · 2 · упавшие попытки QA · 1");
    expect(document.querySelector("#work-stats")!.textContent).not.toContain("нет данных");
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
    act(() => fireEvent.click(row("dispatch-rev")));
    expect(row("dispatch-rev").getAttribute("aria-pressed")).toBe("true");
    // A new session starts empty and reads its own log from the start.
    expect(socket.request("worker.steps")).toMatchObject({ dispatch_id: "dispatch-rev", offset: 0 });
    expect(document.querySelector('#work-chat .ds-aa-step[data-kind="output"]')).toBeNull();
    answerSteps(socket, [{ kind: "log", text: "Проверяю тесты" }], { source: "plain", structure: "unavailable" });
    expect(document.querySelector('#work-chat .ds-aa-step[data-kind="log"] .ds-aa-step-text')!.textContent).toBe("Проверяю тесты");
    expect(within(sessionTabs()).getByText("Структура недоступна: показан хвост обычного лога worker.")).toBeTruthy();
    expect(document.querySelector("#work-runtime")!.getAttribute("data-source")).toBe("plain");
    const select = screen.getByRole("combobox", { name: "Фильтр по роли" }) as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(["", "developer", "review"]);
  });

  test("a page with more steps is followed at once from its offset; an error names its code", () => {
    const { socket } = renderActivity();
    answerSteps(socket, [{ kind: "output", text: "first" }], { more: true, offset: 40 });
    expect(socket.request("worker.steps")).toMatchObject({ dispatch_id: "dispatch-dev", offset: 40 });
    answerSteps(socket, [{ kind: "output", text: "second" }]);
    expect([...document.querySelectorAll("#work-chat .ds-aa-step-text")].map((item) => item.textContent)).toEqual(["first", "second"]);
    const ask = socket.request("worker.steps");
    act(() => fireEvent.click(row("dispatch-rev")));
    const next = socket.request("worker.steps");
    expect(next.id).not.toBe(ask.id);
    act(() => socket.reply({ v: 1, id: next.id, type: "worker.steps", ok: false, error: { code: "not_found", message: "" } }));
    expect(within(sessionTabs()).getAllByText("Шаги worker недоступны: not_found").length).toBeGreaterThan(0);
  });

  test("the events tab is a rail: a head of number, kind and tool over the text, with a kind filter", () => {
    const { socket } = renderActivity();
    answerSteps(socket, DIALOGUE);
    sessionTab("События");
    expect(list().getAttribute("role")).toBe("region");
    expect(list().tabIndex).toBe(0);
    // A tool call holds what the tool returned, so it never reads as one word.
    expect(rows()).toEqual(["Смотрю тесты", "line 1\nline 2", "boom", "Готово"]);
    expect(heads()).toEqual(["#1 · вывод", "#2 · инструмент · Read", "#3 · ошибка", "#4 · отчёт"]);
    const filter = within(sessionTabs()).getByRole("combobox", { name: "Фильтр событий" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.textContent)).toEqual(["Все события", "Вывод", "Инструменты", "Ошибки", "Разрешения"]);
    act(() => fireEvent.change(filter, { target: { value: "tool" } }));
    expect(heads()).toEqual(["#1 · инструмент · Read"]);
    expect(within(sessionTabs()).getByText("1 из 4")).toBeTruthy();
    act(() => fireEvent.change(filter, { target: { value: "error" } }));
    expect(rows()).toEqual(["boom"]);
  });

  test("the access tab shows the launch facts and the environment checks of worker.context", () => {
    const { socket } = renderActivity();
    answerSteps(socket, DIALOGUE);
    const ask = answerContext(socket);
    expect(ask).toMatchObject({ dispatch_id: "dispatch-dev" });
    expect(ask).not.toHaveProperty("offset");
    // The thread footer names the model the context reported.
    expect(document.querySelector("#work-live")!.textContent).toContain("claude-opus-5-5");
    sessionTab("Доступы");
    const access = document.querySelector("#work-access") as HTMLElement;
    const facts = [...access.querySelectorAll(".ds-aa-fact")].map((fact) => [fact.querySelector("dt")!.textContent, fact.querySelector("dd")!.textContent]);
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
    expect([...access.querySelectorAll(".ds-aa-readiness li")].map((item) => item.getAttribute("data-state"))).toEqual(["ok", "skipped", "skipped", "fail"]);
  });

  test("a reset roster empties the session island and the English labels translate the tabs", () => {
    const { socket, id } = renderActivity();
    answerSteps(socket, DIALOGUE);
    act(() => fireEvent.click(document.getElementById("language-toggle")!));
    expect(tabNames()).toEqual(["Session", "Events", "Commits", "Repo Map", "Batch timeline", "Execution", "Access"]);
    sessionTab("Events");
    expect(heads()[1]).toBe("#2 · tool · Read");
    act(() => socket.reply(rosterReply(id, true, [])));
    expect(document.querySelector("#work-session")!.textContent).toContain("No sessions yet");
  });

  test("sessions are one filter row and all of them in roster order, without a limit, inside a scroll region", () => {
    const { socket, id } = renderActivity();
    const many = Array.from({ length: 7 }, (_, index) => ({
      ...ROSTER[0],
      dispatch_id: `dispatch-${index}`,
      batch_id: `batch-${900 + index}`,
      ticket: `#${900 + index}`,
      last_event_at: `2026-11-05T10:${String(10 + index).padStart(2, "0")}:00+00:00`,
    })).reverse();
    act(() => socket.reply(rosterReply(id, true, many)));
    expect(sessionRows()).toEqual(["dispatch-6", "dispatch-5", "dispatch-4", "dispatch-3", "dispatch-2", "dispatch-1", "dispatch-0"]);
    expect(document.querySelector("#work-shown")!.textContent).toBe("7 из 7");
    const sessions = document.querySelector("#work-sessions") as HTMLElement;
    expect(sessions.querySelectorAll(".ds-aa-filters select")).toHaveLength(2);
    expect(within(sessions).queryByRole("button", { name: /Показать/ })).toBeNull();
    const scroller = document.querySelector("#work-list") as HTMLElement;
    expect(scroller.getAttribute("data-scroll")).toBe("list");
    expect(scroller.getAttribute("role")).toBe("region");
  });

  test("the timeline has the time axis on top, the total and the last event at the side and the wait legend", () => {
    const { socket } = renderActivity();
    answerScreen(socket, "orchestration.snapshot", ORCH);
    pageTab("Таймлайн");
    const gantt = document.querySelector("#work-timeline .ds-aa-gantt") as HTMLElement;
    expect(gantt.firstElementChild?.classList.contains("ds-aa-gantt-axis")).toBe(true);
    const ticks = [...gantt.querySelectorAll(".ds-aa-gantt-ticks span")].map((tick) => tick.textContent);
    expect(ticks[0]).toMatch(/^0(м|ч)$/);
    const first = gantt.querySelector(".ds-aa-gantt-row") as HTMLElement;
    expect(first.querySelector(".ds-aa-gantt-name small")?.textContent).not.toMatch(/\d+[hm]\b/);
    expect(first.querySelector(".ds-aa-gantt-last")?.textContent).not.toBe("");
    expect(gantt.getAttribute("role")).toBe("region");
    expect([...document.querySelectorAll("#work-timeline .ds-aa-legend span")].map((item) => item.textContent)).toEqual(["готово", "активно", "ожидание", "блок"]);
    // The task filter keeps one ticket's batches.
    expect(gantt.querySelectorAll(".ds-aa-gantt-row")).toHaveLength(3);
    const filter = within(document.querySelector("#work-timeline") as HTMLElement).getByRole("combobox", { name: "Выбрать задачу" }) as HTMLSelectElement;
    expect([...filter.options].map((option) => option.value)).toEqual(["", "#888", "#887", "#886"]);
    act(() => fireEvent.change(filter, { target: { value: "#887" } }));
    expect([...document.querySelectorAll("#work-timeline .ds-aa-gantt-name b")].map((name) => name.textContent)).toEqual(["#887"]);
  });

  test("a ledger the server cannot read is named on the timeline and statistics tabs", () => {
    const { socket } = renderActivity();
    failScreen(socket, "orchestration.snapshot", "ledger_unavailable");
    expect(document.querySelector('[data-code="ledger_unavailable"]')).toBeNull();
    pageTab("Таймлайн");
    expect(document.querySelector('[data-code="ledger_unavailable"]')!.textContent).toBe("Снимок оркестрации не получен: ledger_unavailable");
    expect(document.querySelector("#work-timeline")!.textContent).toContain("Снимок оркестрации ещё не получен");
  });
});

describe("the commits and Repo Map tabs of a session", () => {
  beforeEach(() => FakeSocket.reset());

  const readThrough = (socket: FakeSocket) => {
    answerSteps(socket, DIALOGUE);
    answerContext(socket);
  };

  test("«Коммиты» lists the batch branch with each commit's role and checks, and the role filter", () => {
    const { socket } = renderActivity(BATCH_ONE);
    readThrough(socket);
    expect(socket.request("batch.commits")).toMatchObject({ batch: "batch-1" });
    answerScreen(socket, "batch.commits", COMMITS);
    expect(badge("Коммиты")).toBe("3");
    // The commits each dispatch made show in its roster row.
    expect(row("d-dev").querySelector("[data-commits]")!.textContent).toBe("⎇ 1");
    expect(row("d-review").querySelector("[data-commits]")).toBeNull();
    sessionTab("Коммиты");
    const tab = document.querySelector("#work-commits") as HTMLElement;
    expect(tab.getAttribute("data-scroll")).toBe("list");
    expect(tab.querySelector(".ds-aa-git-head-l")!.textContent).toContain("⎇ feature/issue-1-x");
    expect(tab.querySelector(".ds-aa-git-head-l")!.textContent).toContain(`main @${COMMITS.base.slice(0, 7)}`);
    expect(tab.querySelector("#work-publication")!.getAttribute("data-state")).toBe(COMMITS.publication.state);
    expect([...tab.querySelectorAll("[data-sha]")].map((commit) => commit.getAttribute("data-sha"))).toEqual(COMMITS.commits.map((commit) => commit.sha));
    const head = tab.querySelector(`[data-sha="${COMMITS.commits[0]!.sha}"]`) as HTMLElement;
    expect(head.className).toContain("ds-aa-commit-head");
    expect(head.querySelector(".ds-aa-grole")!.textContent).toBe("роль не записана");
    expect([...head.querySelectorAll("[data-check]")].map((check) => [check.getAttribute("data-check"), check.getAttribute("data-state")])).toContainEqual([
      "branch_pattern",
      "passed",
    ]);
    expect(tab.querySelector("#work-uncommitted")!.textContent).toContain("Не закоммичено в worktree · 2");
    act(() => fireEvent.click(within(tab).getByRole("button", { name: "Developer · 1" })));
    expect(tab.querySelectorAll("[data-sha]")).toHaveLength(1);
    expect(tab.querySelector("[data-sha]")!.className).toContain("ds-aa-commit-mine");
  });

  test("a reading role says it does not commit and names the snapshot it read", () => {
    const { socket } = renderActivity(BATCH_ONE);
    act(() => fireEvent.click(row("d-review")));
    readThrough(socket);
    answerScreen(socket, "batch.commits", COMMITS);
    sessionTab("Коммиты");
    const note = document.querySelector("#work-commits-note") as HTMLElement;
    expect(note.textContent).toContain("Роль Review не коммитит в эту ветку");
    expect(note.querySelector("code")!.textContent).toBe("6bf1392c");
  });

  test("a batch without commits read names the server code", () => {
    const { socket } = renderActivity(BATCH_ONE);
    readThrough(socket);
    failScreen(socket, "batch.commits", "ledger_unavailable");
    sessionTab("Коммиты");
    expect(within(sessionTabs()).getByText("Коммиты batch не получены: ledger_unavailable")).toBeTruthy();
  });

  test("«Repo Map» groups the session's map by graph step with the budgets and what was left out", () => {
    const { socket } = renderActivity(BATCH_ONE);
    readThrough(socket);
    answerScreen(socket, "batch.commits", COMMITS);
    expect(socket.request("context_package.map")).toMatchObject({ batch: "batch-1", dispatch_id: "d-dev" });
    answerScreen(socket, "context_package.map", MAP);
    expect(badge("Repo Map")).not.toBeNull();
    sessionTab("Repo Map");
    const tab = document.querySelector("#work-repomap") as HTMLElement;
    expect(tab.querySelector("#work-repomap-seeds")!.textContent).toContain("Seeds: 1");
    expect([...tab.querySelectorAll('[data-step="0"] [data-path]')].map((item) => item.getAttribute("data-path"))).toEqual(["a.py"]);
    expect([...tab.querySelectorAll('[data-step="1"] [data-path]')].map((item) => item.getAttribute("data-path"))).toEqual(["b.py", "c.py", "d.py"]);
    expect(tab.querySelector('[data-step="memory"] [data-path="docs/adr/0008.md"]')).not.toBeNull();
    const cut = tab.querySelector('[data-step="cut"]') as HTMLElement;
    expect(cut.querySelector('[data-path="big.py"]')!.textContent).toContain("не хватило бюджета токенов");
    expect(cut.querySelector('[data-path="far.py"]')!.textContent).toContain("дальше глубины графа");
    expect(tab.querySelector(".ds-aa-rm-budget")!.textContent).toContain("Repo Map");
    expect(tab.querySelector("#work-repomap-general")).not.toBeNull();
    expect(tab.querySelector("#work-open-repomap")!.getAttribute("href")).toBe("#/repo-map");
  });

  const openMap = (map: unknown) => {
    const { socket } = renderActivity(BATCH_ONE);
    readThrough(socket);
    answerScreen(socket, "batch.commits", COMMITS);
    answerScreen(socket, "context_package.map", map);
    sessionTab("Repo Map");
    return document.querySelector("#work-repomap") as HTMLElement;
  };
  const gauge = (tab: HTMLElement, label: string) =>
    [...tab.querySelectorAll(".ds-aa-rm-budget .ds-aa-rm-line")].find((line) => line.firstElementChild?.textContent === label)?.querySelector("b")?.textContent;
  const ru = (value: number) => value.toLocaleString("ru-RU");

  test("«Repo Map» measures the Repo Map and the symbol graph against their own budgets and names each reason", () => {
    const tab = openMap(MAP);
    expect(gauge(tab, "Repo Map")).toBe(`${ru(3900)} / ${ru(4000)}`);
    expect(gauge(tab, "symbol_graph")).toBe(`${ru(144)} / ${ru(80000)}`);
    const cut = tab.querySelector('[data-step="cut"]') as HTMLElement;
    expect(cut.querySelector('[data-path="big.py"]')!.textContent).toContain("не хватило бюджета токенов");
    expect(cut.querySelector('[data-path="huge.py"]')!.textContent).toContain("нет пути от seeds");
    expect(cut.querySelector('[data-path="lone.py"]')!.textContent).toContain("вне графа пакета (глубина 2)");
    expect(tab.querySelector("#work-repomap-reasons")!.textContent).toBe("не хватило бюджета токенов: 1 · нет пути от seeds: 1 · вне графа пакета: 1");
  });

  test("«Repo Map» counts every reason even when the list of left-out files is truncated", () => {
    const truncated = {
      ...MAP,
      selection: { ...MAP.selection, budget_excluded: 2100, unreachable: 7, no_path: 3, excluded_truncated: true },
    };
    const tab = openMap(truncated);
    expect(tab.querySelector("#work-repomap-reasons")!.textContent).toBe(`не хватило бюджета токенов: ${ru(2100)} · нет пути от seeds: 7 · вне графа пакета: 3`);
    expect(tab.textContent).toContain("Список исключённых файлов усечён.");
  });

  test("«Repo Map» of a package without the Repo Map's reasons shows a dash, never a budget it did not measure", () => {
    const old = {
      ...MAP,
      selection: { ...MAP.selection, budget_excluded: null, unreachable: null },
      excluded: MAP.excluded.filter((item) => item.reason === "no-path"),
      budgets: { ...MAP.budgets, repo_map_tokens: null, package_max_tokens: null },
    };
    const tab = openMap(old);
    expect(gauge(tab, "Repo Map")).toBe(`— / ${ru(4000)}`);
    expect(gauge(tab, "symbol_graph")).toBe(`${ru(144)} / —`);
    expect(tab.querySelector("#work-repomap-reasons")!.textContent).toBe("не хватило бюджета токенов: — · нет пути от seeds: — · вне графа пакета: 1");
  });

  test("a session without a recorded map says so", () => {
    const { socket } = renderActivity(BATCH_ONE);
    readThrough(socket);
    answerScreen(socket, "batch.commits", COMMITS);
    failScreen(socket, "context_package.map", "not_found");
    sessionTab("Repo Map");
    expect(document.querySelector("#work-repomap")!.textContent).toBe("Context Package этой сессии не записан или собран без Repo Map.");
  });
});

describe("the session tabs of a long or supervised session", () => {
  beforeEach(() => FakeSocket.reset());

  test("a long session keeps its newest 500 steps", () => {
    const { socket } = renderActivity();
    const many = Array.from({ length: 600 }, (_, index) => ({ kind: "output", text: `bulk ${index}` }));
    answerSteps(socket, many);
    sessionTab("События");
    expect(list().querySelectorAll(".ds-aa-vtl-item")).toHaveLength(500);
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
    expect(route.querySelector('[data-step="Developer"]')!.getAttribute("data-state")).toBe("current");
    expect(route.querySelector('[data-step="Publish"]')!.getAttribute("data-state")).toBe("done");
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
    expect([...list().querySelectorAll(".ds-aa-vtl-item")].map((item) => item.getAttribute("data-kind"))).toEqual(["stage", "stage-result"]);
  });

  test("a session the runtime does not observe says so in the execution tab", () => {
    renderActivity();
    sessionTab("Выполнение");
    expect(within(sessionTabs()).getByText(/Runtime не наблюдает это выполнение/)).toBeTruthy();
  });
});

describe("the trash icon of a batch header (#1355)", () => {
  beforeEach(() => FakeSocket.reset());

  const CLOSED = [
    { ...ROSTER[0], dispatch_id: "dispatch-old", batch_id: "batch-old", state: "reported", batch_state: "completed", batch_deletable: true },
    { ...ROSTER[1], dispatch_id: "dispatch-old-rev", batch_id: "batch-old", state: "reported", batch_state: "completed", batch_deletable: true },
  ];
  const trash = (target: string) => document.querySelector(`.ds-aa-trash[data-trash="batch"][data-target="${target}"]`) as HTMLButtonElement;
  const MARK_DELETE = {
    command_id: "batch-mark-delete",
    title: "Пометить batch на удаление",
    section: "agent-activity",
    reversibility: "terminal-coordinator-action",
    reversibility_label: "⚠ решение",
    needs_confirmation: true,
    confirmation_reason: "Batch помечается на удаление.",
    typed_confirmation: null,
    read_only: false,
    inputs: ["batch"],
    available: true,
    plan_required: false,
    fields: ["batch", "approved_by", "approved_at", "reason"].map((dest) => ({
      dest,
      flag: `--${dest.replace("_", "-")}`,
      required: dest === "batch",
      repeatable: false,
      choices: null,
      help: "",
      default: null,
      takes_value: true,
    })),
  };
  const confirmMarking = (approver: string, reason: string) => {
    const dialog = document.querySelector("#mark-delete-confirm") as HTMLElement;
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-approver")!, { target: { value: approver } }));
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-reason")!, { target: { value: reason } }));
    act(() => fireEvent.click(dialog.querySelector("#mark-delete-ok")!));
  };

  test("only a batch header carries a trash icon, enabled for a closed batch", () => {
    renderActivity([...ROSTER, ...CLOSED]);
    expect(document.querySelectorAll(".ds-aa-trash")).toHaveLength(2);
    expect(document.querySelectorAll('.ds-aa-row .ds-aa-trash, [data-trash="ticket"], [data-trash="dispatch"]')).toHaveLength(0);
    expect(trash("batch-old").closest(".ds-aa-batch-head")).not.toBeNull();
    expect(trash("batch-old").disabled).toBe(false);
    expect(trash("batch-885").disabled).toBe(true);
    expect(trash("batch-885").title).toBe("Удалить можно только закрытый batch");
  });

  test("the confirmation lists the dispatches and runs batch-mark-delete through the server confirmation", () => {
    const { socket } = renderActivity([...ROSTER, ...CLOSED]);
    act(() => fireEvent.click(trash("batch-old")));
    const dialog = document.querySelector("#mark-delete-confirm") as HTMLElement;
    expect(dialog.getAttribute("data-batch")).toBe("batch-old");
    expect([...dialog.querySelectorAll("[data-dispatch]")].map((item) => item.getAttribute("data-dispatch"))).toEqual(["dispatch-old", "dispatch-old-rev"]);
    const ok = dialog.querySelector("#mark-delete-ok") as HTMLButtonElement;
    expect(ok.disabled).toBe(true);
    act(() => fireEvent.change(dialog.querySelector("#mark-delete-approver")!, { target: { value: "operator" } }));
    expect(ok.disabled).toBe(true);
    confirmMarking("operator", "closed work");
    expect(document.querySelector("#mark-delete-confirm")).toBeNull();

    // The screen's command panel reads its section and asks the server's confirmation of the class.
    const catalog = socket.request("job.catalog");
    expect(catalog).toMatchObject({ section: "agent-activity" });
    act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, commands: [MARK_DELETE], cancel_reason: CANCEL_REASON }));
    expect(socket.sent.some((body) => body.type === "job.start")).toBe(false);
    const confirm = screen.getByRole("dialog");
    expect(confirm.textContent).toContain("Пометить batch batch-old на удаление");
    act(() => fireEvent.click(within(confirm).getByRole("button", { name: "Запустить" })));

    const start = socket.request("job.start");
    expect(start).toMatchObject({
      command_id: "batch-mark-delete",
      confirmed: true,
      values: { batch: "batch-old", approved_by: "operator", reason: "closed work" },
    });
    const values = start.values as Record<string, string>;
    expect(values.approved_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
    expect(Object.keys(values).sort()).toEqual(["approved_at", "approved_by", "batch", "reason"]);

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

  test("a refused marking shows the coordinator's last line", () => {
    const { socket } = renderActivity(CLOSED);
    act(() => fireEvent.click(trash("batch-old")));
    confirmMarking("operator", "noise");
    const catalog = socket.request("job.catalog");
    act(() => socket.reply({ v: 1, id: catalog.id, type: "job.catalog", ok: true, commands: [MARK_DELETE], cancel_reason: CANCEL_REASON }));
    act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Запустить" })));
    const start = socket.request("job.start");
    act(() =>
      socket.reply(
        jobReply(start.id, "job.start", {
          id: "job-8",
          command_id: "batch-mark-delete",
          phase: "failed",
          done: true,
          returncode: 2,
          cursor: 1,
          output: [{ channel: "stderr", text: "batch is not closed\n" }],
        }),
      ),
    );
    const notice = document.querySelector("#mark-delete-notice") as HTMLElement;
    expect(notice.getAttribute("data-kind")).toBe("err");
    expect(notice.textContent).toContain("batch is not closed");
  });

  test("a batch being deleted is labelled and its trash is disabled", () => {
    const deleting = { ...CLOSED[1], dispatch_id: "dispatch-left", batch_id: "batch-gone", batch_state: "deleting", batch_deletable: false };
    renderActivity([...CLOSED, deleting]);
    const title = document.querySelector('[data-batch-group="batch-gone"] [data-batch-title]') as HTMLElement;
    expect(title.querySelector("[data-batch-deleting]")!.textContent).toContain("Удаляется");
    expect(row("dispatch-left").querySelector(".ds-aa-st [data-icon]")!.getAttribute("data-icon")).toBe("trash");
    expect(trash("batch-gone").disabled).toBe(true);
  });

  test("the batch confirmation lists every dispatch of the batch, also those a role filter hides", () => {
    const many = Array.from({ length: 7 }, (_, index) => ({
      ...CLOSED[index % 2]!,
      dispatch_id: `dispatch-many-${index}`,
      started_at: `2026-11-05T10:0${index}:00+00:00`,
    }));
    renderActivity(many);
    const role = screen.getByRole("combobox", { name: "Фильтр по роли" }) as HTMLSelectElement;
    act(() => fireEvent.change(role, { target: { value: "developer" } }));
    expect(sessionRows()).toHaveLength(4);
    act(() => fireEvent.click(trash("batch-old")));
    const listed = [...document.querySelectorAll("#mark-delete-confirm [data-dispatch]")].map((item) => item.getAttribute("data-dispatch"));
    expect(listed).toEqual(many.map((entry) => entry.dispatch_id));
  });

  test("coalesces consecutive Antigravity output chunks, promotes Turn end_turn to result, and renders tool args", () => {
    const agy = { ...ROSTER[0], dispatch_id: "dispatch-agy", runtime: "antigravity", role: "code-review" };
    const { socket } = renderActivity([agy]);
    const legend = document.querySelector(".ds-aa-sources [data-source='structured']") as HTMLElement;
    expect(legend.textContent).toContain("Claude Code, Antigravity");
    answerSteps(socket, [
      { kind: "tool", text: "read_file: harness/orchestration/contract.py" },
      { kind: "tool-result", text: "read_file: completed" },
      { kind: "output", text: "Отчёт `code" },
      { kind: "output", text: "-review` готов." },
      { kind: "result", text: "Turn end_turn" },
    ]);
    const chat = document.querySelector("#work-chat") as HTMLElement;
    // Older Antigravity logs ending with Turn end_turn promote the final assistant message into result (no raw text).
    expect(chat.querySelectorAll('.ds-aa-step[data-kind="output"]')).toHaveLength(0);
    const result = chat.querySelector('.ds-aa-step[data-kind="result"]') as HTMLElement;
    expect(result.querySelector(".ds-aa-step-key-label")!.textContent).toBe("Отчёт · Review");
    expect(result.textContent).not.toContain("Turn end_turn");
    const verb = chat.querySelector('.ds-aa-step[data-kind="tool"] .ds-aa-verb') as HTMLElement;
    const arg = chat.querySelector('.ds-aa-step[data-kind="tool"] .ds-aa-arg') as HTMLElement;
    expect(verb.textContent).toBe("read_file");
    expect(arg.textContent).toBe("harness/orchestration/contract.py");
    sessionTab("События");
    expect(rows()).toEqual(["read_file: completed", "Отчёт `code-review` готов."]);
  });

  test("renders publish dispatches as Publisher, links opened PR, and shows retry back-arrows", () => {
    const baseBatch = { ...ROSTER[0], ticket: "#1591", batch_id: "batch-1591", runtime: "antigravity" };
    const entries = [
      { ...baseBatch, dispatch_id: "d-arch", role: "architect", purpose: "work", state: "reported", started_at: "2026-12-23T06:56:00Z", last_event_at: "2026-12-23T07:03:00Z" },
      { ...baseBatch, dispatch_id: "d-dev-1", role: "developer", purpose: "work", state: "reported", started_at: "2026-12-23T07:04:00Z", last_event_at: "2026-12-23T07:10:00Z" },
      { ...baseBatch, dispatch_id: "d-rev-1", role: "code-review", purpose: "work", state: "reported", started_at: "2026-12-23T07:11:00Z", last_event_at: "2026-12-23T07:13:00Z" },
      { ...baseBatch, dispatch_id: "d-dev-2", role: "developer", purpose: "work", state: "reported", started_at: "2026-12-23T07:14:00Z", last_event_at: "2026-12-23T07:18:00Z" },
      { ...baseBatch, dispatch_id: "d-pub", role: "developer", purpose: "publish", state: "reported", started_at: "2026-12-23T07:20:00Z", last_event_at: "2026-12-23T07:20:05Z" },
    ];
    const ledgerWithPr = {
      ...ORCH,
      ledger: {
        ...ORCH.ledger,
        batches: [
          {
            batch_id: "batch-1591",
            ticket: "#1591",
            state: "completed",
            created_at: "2026-12-23T06:55:00Z",
            branch: "feature/issue-1591-config",
            pr_created_at: "2026-12-23T07:25:00Z",
            pr_url: "https://github.com/PVMalove/agent-harness-next/pull/1599",
            pr_state: "found",
          },
        ],
      },
    };
    const { socket } = renderActivity(entries);
    const orchReq = socket.sent.find((frame) => frame.type === "orchestration.snapshot");
    if (orchReq) act(() => socket.reply(screenPage(orchReq.id, "orchestration.snapshot", JSON.stringify(ledgerWithPr))));
    // Publish row and session header show Publisher instead of Developer.
    expect(row("d-pub").querySelector(".ds-aa-row-top b")!.textContent).toBe("Publisher");
    expect(row("d-pub").querySelector(".ds-aa-badge [data-icon]")!.getAttribute("data-icon")).toBe("upload");
    expect(document.querySelector("#work-session .ds-aa-h")!.textContent).toContain("Publisher");
    // PR node is an active link with done state.
    const prNode = document.querySelector('#work-route a[data-step="PR"]') as HTMLAnchorElement;
    expect(prNode).not.toBeNull();
    expect(prNode.getAttribute("href")).toBe("https://github.com/PVMalove/agent-harness-next/pull/1599");
    expect(prNode.getAttribute("data-state")).toBe("done");
    // Retry back-arrows and loop chip show Review -> Developer retry.
    expect(document.querySelector('#work-route [data-retry-back="true"]')).not.toBeNull();
    expect(document.querySelector('#work-route [data-retries="1"]')).not.toBeNull();
    expect(document.querySelector('[data-retry-from="Review"]')!.textContent).toContain("Review → Developer");
  });

  test("renders Antigravity QA stage output line by line inside a collapsible stage card without coalescing", () => {
    const qa = { ...ROSTER[0], dispatch_id: "dispatch-qa-agy", runtime: "antigravity", role: "qa" };
    const { socket } = renderActivity([qa]);
    answerSteps(
      socket,
      [
        { kind: "stage", text: "lint" },
        { kind: "output", text: "line one" },
        { kind: "output", text: "line two" },
        { kind: "stage-result", text: "lint: pass · exit 0 · 0.5 s" },
      ],
      { source: "stages" },
    );
    const chat = document.querySelector("#work-chat") as HTMLElement;
    const card = chat.querySelector('[data-qa-stage-card="lint"]') as HTMLElement;
    expect(card).not.toBeNull();
    expect(card.querySelector(".ds-aa-fold-meta")!.textContent).toBe("lint: pass · exit 0 · 0.5 s");
    expect(card.querySelector(".ds-aa-term-body")!.textContent).toBe("line one\nline two");
    sessionTab("События");
    expect(rows()).toEqual(["lint", "line one", "line two", "lint: pass · exit 0 · 0.5 s"]);
  });

  test("shows the error type next to collect_failed when steps.subscribe fails", () => {
    const { socket, id } = renderActivity();
    act(() =>
      socket.reply({
        v: 1,
        id,
        type: "steps.subscribe",
        ok: false,
        error: { code: "collect_failed", message: "FileNotFoundError" },
      }),
    );
    const alert = document.querySelector('[role="alert"][data-code="collect_failed"]') as HTMLElement;
    expect(alert.textContent).toContain("Поток шагов не получен: collect_failed (FileNotFoundError)");
  });

  test("maps verification and diagnostician roles to icons, labels, and route nodes", () => {
    expect(roleIcon("verification")).toBe("shield");
    expect(roleIcon("diagnostician")).toBe("diagnostician");
    expect(roleName("verification")).toBe("Verification");
    expect(roleName("diagnostician")).toBe("Diagnostician");
    const baseBatch = { ...ROSTER[0], ticket: "#1616", batch_id: "batch-1616", runtime: "antigravity" };
    renderActivity([
      { ...baseBatch, dispatch_id: "d-diag", role: "diagnostician", state: "reported" },
      { ...baseBatch, dispatch_id: "d-ver", role: "verification", state: "working" },
    ]);
    expect(row("d-diag").querySelector(".ds-aa-badge [data-icon]")!.getAttribute("data-icon")).toBe("diagnostician");
    expect(row("d-ver").querySelector(".ds-aa-badge [data-icon]")!.getAttribute("data-icon")).toBe("shield");
    expect(row("d-diag").querySelector(".ds-aa-badge svg path")).not.toBeNull();
    const route = document.querySelector("#work-route") as HTMLElement;
    expect([...route.querySelectorAll("[data-step]")].map((node) => node.getAttribute("data-step"))).toEqual([
      "Diagnostician",
      "Architect",
      "Developer",
      "Review",
      "QA",
      "Verification",
      "Publish",
      "PR",
    ]);
  });

  test("renders direct /fast-implement runs as separate groups with badges and skips batch requests", () => {
    const fastOne = {
      ...ROSTER[0],
      dispatch_id: "fast-1",
      batch_id: "",
      batch_state: "",
      batch_deletable: false,
      ticket: "#1616",
      role: "developer",
      purpose: "fast-implement",
      state: "working",
    };
    const fastTwo = {
      ...fastOne,
      dispatch_id: "fast-2",
      ticket: "#1616",
      last_event_at: "2026-11-05T09:59:00+00:00",
    };
    const { socket } = renderActivity([fastOne, fastTwo]);
    expect(document.querySelectorAll('[data-fast-implement="true"]')).toHaveLength(3); // 2 groups + direct route
    expect(document.querySelectorAll('.ds-aa-batch .ds-aa-trash')).toHaveLength(0);
    expect(document.querySelectorAll('.ds-aa-batch .ds-aa-download')).toHaveLength(0);
    expect(document.querySelector("#work-session .ds-aa-sess-head [data-fast-implement-badge='true']")!.textContent).toBe("/fast-implement");
    expect(document.querySelector("#work-route")!.textContent).toContain("Без batch координатора");
    answerSteps(socket, DIALOGUE);
    answerContext(socket);
    expect(socket.sent.some((body) => body.type === "batch.commits")).toBe(false);
    expect(socket.sent.some((body) => body.type === "context_package.map")).toBe(false);
    expect(socket.sent.some((body) => body.type === "reports.timeline")).toBe(false);
    expect(socket.sent.some((body) => body.type === "reports.report")).toBe(false);
  });
});

describe("batch collapse and log download", () => {
  beforeEach(() => {
    FakeSocket.reset();
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  test("collapses and expands batches without dropping selection and persists to localStorage", () => {
    const second = {
      ...ROSTER[1],
      dispatch_id: "dispatch-second",
      batch_id: "batch-other",
      ticket: "#999",
    };
    renderActivity([ROSTER[0], ROSTER[1], second] as unknown);
    expect(sessionRows()).toEqual(["dispatch-dev", "dispatch-rev", "dispatch-second"]);
    const toggle = document.querySelector('[data-batch-toggle="batch-885"]') as HTMLButtonElement;
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(document.querySelector("#work-session")).not.toBeNull();

    // Select a session inside batch-885, then collapse batch-885: selection stays open.
    act(() => fireEvent.click(row("dispatch-dev")));
    act(() => fireEvent.click(toggle));
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(sessionRows()).toEqual(["dispatch-second"]);
    expect(document.querySelector("#work-session")).not.toBeNull();
    expect(JSON.parse(window.localStorage.getItem("harness-console-collapsed-batches") || "[]")).toEqual(["batch-885"]);

    // Remount restores collapsed state from localStorage.
    cleanup();
    renderActivity([ROSTER[0], ROSTER[1], second] as unknown);
    const restored = document.querySelector('[data-batch-toggle="batch-885"]') as HTMLButtonElement;
    expect(restored.getAttribute("aria-expanded")).toBe("false");
    expect(sessionRows()).toEqual(["dispatch-second"]);

    // Expand again.
    act(() => fireEvent.click(restored));
    expect(restored.getAttribute("aria-expanded")).toBe("true");
    expect(sessionRows()).toEqual(["dispatch-dev", "dispatch-rev", "dispatch-second"]);
  });

  test("renders download buttons on coordinator batches and reports download errors", async () => {
    const closed = { ...ROSTER[1], dispatch_id: "dispatch-closed", batch_id: "batch-closed", batch_state: "merged" };
    renderActivity([ROSTER[0], closed] as unknown);
    const buttons = document.querySelectorAll('.ds-aa-download[data-download="batch"]');
    expect(buttons).toHaveLength(2);

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("fail", { status: 500 }));
    await act(async () => {
      fireEvent.click(document.querySelector('.ds-aa-download[data-target="batch-closed"]') as HTMLButtonElement);
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/batches/batch-closed/logs.zip", { credentials: "same-origin" });
    const alert = document.querySelector("#batch-download-notice") as HTMLElement;
    expect(alert.getAttribute("role")).toBe("alert");
    expect(alert.textContent).toContain("HTTP 500");

    fetchSpy.mockRejectedValueOnce(new TypeError("network down"));
    await act(async () => {
      fireEvent.click(document.querySelector('.ds-aa-download[data-target="batch-closed"]') as HTMLButtonElement);
    });
    expect(document.querySelector("#batch-download-notice")!.textContent).toContain("ошибка сети");
  });

  test("downloads a zip blob with filename from Content-Disposition", async () => {
    renderActivity([ROSTER[0]] as unknown);
    const blob = new Blob([new Uint8Array([80, 75, 5, 6])], { type: "application/zip" });
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(blob, {
        status: 200,
        headers: {
          "content-type": "application/zip",
          "content-disposition": 'attachment; filename="batch-custom-logs.zip"',
        },
      }),
    );
    const createUrl = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:batch-log");
    const revokeUrl = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);

    await act(async () => {
      fireEvent.click(document.querySelector('.ds-aa-download[data-target="batch-885"]') as HTMLButtonElement);
    });
    expect(fetchSpy).toHaveBeenCalledWith("/api/batches/batch-885/logs.zip", { credentials: "same-origin" });
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(revokeUrl).toHaveBeenCalledWith("blob:batch-log");
    expect(document.querySelector("#batch-download-notice")).toBeNull();
  });
});
