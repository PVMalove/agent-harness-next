import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider, translate } from "../../harness/console/frontend/src/i18n";
import {
  NO_FILTERS,
  qaLogText,
  reportSectionLines,
  reportSections,
  reportsById,
  roleFlowText,
  selectStages,
} from "../../harness/console/frontend/src/reports/format";
import type { Translate } from "../../harness/console/frontend/src/reports/format";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { parseBrief, parseReports, parseTimeline } from "../../harness/console/frontend/src/ws/ledger";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import BRIEF from "./fixtures/reports-brief.json";
import FACTS from "./fixtures/reports-facts.json";
import REPORT from "./fixtures/reports-report.json";
import REPORTS from "./fixtures/reports.json";
import TIMELINE from "./fixtures/reports-timeline.json";

const answered = new Set<unknown>();

/** Answer every open request of `type` with `value` as a paged snapshot. */
function answer(socket: FakeSocket, type: string, value: unknown, cached = true) {
  const pending = socket.sent.filter((body) => body.type === type && !answered.has(body.id));
  for (const body of pending) {
    answered.add(body.id);
    const page = screenPage(body.id, type, JSON.stringify(value), { cached, age: 3 });
    if (type === "reports.report" || type === "reports.brief" || type === "reports.timeline") {
      delete page.cached;
      delete page.age_seconds;
    }
    act(() => socket.reply(page));
  }
}

function renderReports(language = "", snapshot: unknown = REPORTS, report: unknown = REPORT) {
  window.location.hash = `#/reports${language}`;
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
  answer(socket, "reports.snapshot", snapshot);
  answer(socket, "reports.report", report);
  return socket;
}

const content = () => document.querySelector("main#content")?.textContent ?? "";
const tab = (name: RegExp) => act(() => fireEvent.click(screen.getByRole("tab", { name })));
/* The TUI facts the v4 «Отчёты и публикация» screen does not repeat (docs/rfc/web-console-v4.md
   R8): the batch history with its dates and PR timing lives on Orchestration, the KPI strip holds
   the mockup's four cards (role reports, first-pass QA, evidence completeness, Release Gate)
   instead of the TUI's risk and blocker counters and their captions, the report text is a folded
   card whose title is not the TUI section title, the QA lane shows its steps and the run's tail
   rather than the TUI's log header lines, and the chronology lists its events by role rather than
   in the TUI's sentence form. */
const TUI_ONLY = new Set([
  "Отчётов",
  "Evidence полно",
  "4 / 4  (100%)",
  "output, risks, blockers",
  "Задержка отчёта",
  "45 мин / 50 мин",
  "p50 / p95",
  "0 / 1  (0%)",
  "по тикетам",
  "С рисками",
  "⚠ 1",
  "отчёты с записанным риском",
  "С блокерами",
  "отчёты с блокером",
  "✖ отчёт получен · ошибка",
  "▶ в работе · отчёта ещё нет",
  "✔ отчёт получен · завершено",
  "▶ в работе",
  "08.11.2026 09:00 UTC",
  "PR ещё не создан",
  "08.11.2026 08:00 UTC",
  "✔ завершён",
  "01.11.2026 08:00 UTC",
  "до PR: 1 дн 2 ч",
  "Вывод",
  "Следующее действие",
  "попытки qa-lane: 1",
  "2026-11-08T11:40:00+00:00 · d-qa · collect: лог QA не найден",
  "qa-run-1.log · 2026-11-08T11:58:00+00:00 · d-qa · #887 · отчёт: failed",
  "итог: failed — команд 2, с ошибкой 1 (pytest -q tests/console: exit 1)",
  "хвост лога (последние 2 из 42 строк):",
  "batch создан",
  "developer: d-dev, итог: reported",
  "отчёт developer: completed",
  "review: d-rev, итог: reported",
  "отчёт review: completed",
  "qa: d-qa, итог: reported",
  "developer: d-wip, итог: working",
  "отчёт qa: failed",
  "решение coordinator: developer-retry → developer (policy:auto) — QA упал",
]);
/** A TUI status is a symbol plus words; the mockup's rows show the words only. */
const words = (fact: string) => fact.replace(/^[✔▶Ⅱ○✖⚠] /, "");
const order = () => [...document.querySelectorAll("#report-list [data-stage]")].map((row) => row.getAttribute("data-stage"));
const evidenceMarks = () =>
  [...document.querySelectorAll("#reports-evidence .ds-evidence-row")].map((row) =>
    [...row.querySelectorAll(".ds-evidence-cell")].map((cell) => MARKS[cell.getAttribute("data-cell")!]).join(""),
  );
/** A cell's state as one character, so a row of the matrix reads at a glance in the expectations. */
const MARKS: Record<string, string> = { present: "✓", stale: "!", missing: "—", none: "·" };

describe("the Reports route", () => {
  beforeEach(() => {
    FakeSocket.reset();
    answered.clear();
  });

  test("shows every fact the TUI shows for the same snapshot", () => {
    const socket = renderReports();
    expect(socket.request("reports.snapshot")).toMatchObject({ force: false });
    expect(socket.request("reports.report")).toMatchObject({ dispatch_id: "d-qa" });
    let shown = content();
    tab(/Evidence и хронология$/);
    answer(socket, "reports.timeline", TIMELINE);
    shown += content();
    // An Evidence row shows the check command and its evidence as name and detail.
    const missing = (FACTS as string[]).filter(
      (fact) => !TUI_ONLY.has(fact) && !words(fact).split(" — ").every((part) => shown.includes(part)),
    );
    expect(missing).toEqual([]);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Отчёты и публикация");
  });

  test("the stage list follows the TUI order and filters; the report body stays text", () => {
    const socket = renderReports();
    expect(order()).toEqual(["d-qa", "d-wip", "d-rev", "d-dev", "d-arch-888", "d-old"]);
    act(() => fireEvent.change(document.querySelector("#report-status") as HTMLElement, { target: { value: "working" } }));
    expect(order()).toEqual(["d-wip", "d-arch-888"]);
    expect(document.querySelector("#report-state")!.textContent).toBe("в работе");
    expect(document.querySelector("#report-none")!.textContent).toBe("нет отчёта");
    act(() => fireEvent.change(document.querySelector("#report-status") as HTMLElement, { target: { value: "all" } }));
    act(() => fireEvent.click(within(document.querySelector("#report-types")!).getByRole("button", { name: "Review" })));
    expect(order()).toEqual(["d-rev"]);
    answer(socket, "reports.report", { output: "<img src=x onerror=alert(1)>", risks: { status: "none", details: "" } });
    expect(document.querySelector("img")).toBeNull();
    expect(content()).toContain("<img src=x onerror=alert(1)>");
  });

  test("the v4 layout: header actions, four KPI cards, three pill tabs, the filter row, rows and the report with its QA lane", () => {
    const socket = renderReports();
    expect(document.querySelector(".ds-page.ds-fit[data-section=Reports]")).not.toBeNull();
    // Reports reads reports.* only: no orchestration snapshot is asked for.
    expect(socket.sent.filter((body) => body.type === "orchestration.snapshot")).toEqual([]);
    const actions = document.querySelector(".ds-page-head .ds-head-actions")!;
    expect([...actions.querySelectorAll("button")].map((item) => item.id)).toEqual(["reports-refresh", "reports-export"]);
    expect(actions.querySelector("#reports-export svg")).not.toBeNull();
    expect(document.querySelector("#reports-updated")!.textContent).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    expect([...document.querySelectorAll("#reports-kpi .ds-rp-kpi")].map((card) => card.id)).toEqual([
      "reports-kpi-roles",
      "reports-kpi-qa",
      "reports-kpi-evidence",
      "reports-kpi-gate",
    ]);
    expect([...document.querySelectorAll("#reports-tabs .ds-pipe-label")].map((item) => item.textContent)).toEqual([
      "Отчёты ролей",
      "Публикация и Release Gate",
      "Evidence и хронология",
    ]);
    expect(document.querySelector("main .orch-pill")).toBeNull();
    const row = document.querySelector("#report-filter-row")!;
    expect(row.querySelector("select#report-status")).not.toBeNull();
    expect(row.querySelector(".ds-rp-search svg")).not.toBeNull();
    expect(row.querySelector("input#reports-search")).not.toBeNull();
    expect(document.querySelector("#report-more-filters")).toBeNull();
    act(() => fireEvent.click(document.querySelector("#report-more") as HTMLElement));
    expect(document.querySelector("#report-more-filters #report-batch")).not.toBeNull();
    const first = document.querySelector("#report-list .ds-rp-stage")!;
    expect([...first.children].map((item) => item.getAttribute("class")!.split(" ")[0])).toEqual([
      "ds-rp-role",
      "ds-rp-stage-main",
      "ds-rp-pill",
      "ds-rp-time",
    ]);
    expect(first.querySelector(".ds-rp-pill")!.textContent).toBe("отчёт · ошибка");
    expect(first.querySelector(".ds-rp-time")!.textContent).toBe("12:00");
    const detail = document.querySelector("#report-detail")!;
    const blocks = ["#report-meta", "#report-prompt", "#report-text", "#report-files", "#report-checks", "#report-conclusion", "#qa-lane"];
    const tops = blocks.map((selector) => [...detail.querySelectorAll("*")].indexOf(detail.querySelector(selector)!));
    expect(tops.every((index) => index >= 0)).toBe(true);
    expect([...tops].sort((a, b) => a - b)).toEqual(tops);
    expect(detail.querySelector("#report-meta")!.textContent).not.toMatch(/T\d{2}:/);
    expect(detail.querySelectorAll("#report-checks .ds-rp-check")).toHaveLength(3);
    expect(detail.querySelector("#report-next")!.textContent).toBe("developer-retry");
    expect(detail.querySelector("#report-conclusion")!.getAttribute("data-state")).toBe("blocked");
    expect(detail.querySelectorAll("#qa-lane .ds-rp-step")).toHaveLength(2);
    expect(detail.querySelector("#qa-log-tail pre")!.textContent).toContain("FAILED tests/console/test_reports.py::test_kpi");
    expect(document.querySelector("#batch-list")).toBeNull();
  });

  test("the launch card asks for the dispatch brief only once it is opened and shows it as text", () => {
    const socket = renderReports();
    const briefs = () => socket.sent.filter((body) => body.type === "reports.brief");
    const toggle = () => act(() => fireEvent.click(document.querySelector("#report-prompt .ds-rp-card-toggle") as HTMLElement));
    expect(briefs()).toEqual([]);
    expect(document.querySelector("#report-prompt .ds-rp-preview")!.textContent).toBe("Роль: QA · batch b-887 · тикет #887");
    toggle();
    expect(briefs()).toHaveLength(1);
    expect(socket.request("reports.brief")).toEqual({ id: expect.anything(), type: "reports.brief", dispatch_id: "d-qa" });
    expect(document.querySelector("#report-prompt-body")!.textContent).toContain("Загрузка брифа…");
    answer(socket, "reports.brief", { ...BRIEF, objective: ["<img src=x onerror=alert(1)>", ...BRIEF.objective] });
    const body = document.querySelector("#report-prompt-body")!.textContent!;
    for (const line of [
      "Роль: QA · batch b-887 · тикет #887",
      "Ветка: feature/issue-887",
      "Цель: work · доступ read-only",
      ...BRIEF.objective,
      "Разрешённые пути: harness/console/, tests/console/",
      ...BRIEF.prohibited_changes,
      ...BRIEF.verification_commands,
      "Гейты: review, qa",
    ]) {
      expect(body).toContain(line);
    }
    expect(body).not.toContain("Область записи");
    expect(document.querySelector("#report-prompt img")).toBeNull();
    toggle();
    toggle();
    expect(briefs()).toHaveLength(1);
  });

  test("parseBrief accepts the allowlisted brief only", () => {
    expect(parseBrief(BRIEF)?.role).toBe("qa");
    expect(parseBrief({ ...BRIEF, worktree: "/work/project" })).toBeNull();
    expect(parseBrief({ ...BRIEF, objective: [1] })).toBeNull();
    expect(parseBrief([])).toBeNull();
  });

  test("the search reads ticket, role, outcome and dispatch; the status select reads the report state", () => {
    renderReports();
    act(() => fireEvent.change(document.querySelector("#reports-search") as HTMLElement, { target: { value: "rev" } }));
    expect(order()).toEqual(["d-rev"]);
    act(() => fireEvent.change(document.querySelector("#reports-search") as HTMLElement, { target: { value: "failed" } }));
    expect(order()).toEqual(["d-qa"]);
    act(() => fireEvent.change(document.querySelector("#reports-search") as HTMLElement, { target: { value: "#886" } }));
    expect(order()).toEqual(["d-old"]);
    act(() => fireEvent.change(document.querySelector("#reports-search") as HTMLElement, { target: { value: "" } }));
    act(() => fireEvent.change(document.querySelector("#report-status") as HTMLElement, { target: { value: "blocked" } }));
    expect(order()).toEqual(["d-qa"]);
    act(() => fireEvent.change(document.querySelector("#report-status") as HTMLElement, { target: { value: "attention" } }));
    expect(order()).toEqual(["d-rev"]);
    act(() => fireEvent.change(document.querySelector("#report-status") as HTMLElement, { target: { value: "passed" } }));
    expect(order()).toEqual(["d-dev", "d-old"]);
  });

  test("a batch chip filters the list, and the order select reverses it", () => {
    renderReports();
    expect([...document.querySelectorAll("#report-batches [data-batch]")].map((chip) => chip.getAttribute("data-batch"))).toEqual(["b-887", "b-888", "b-886"]);
    expect(document.querySelector('#report-batches [data-batch="b-886"]')!.textContent).toContain("PR #1011 ок");
    act(() => fireEvent.click(document.querySelector('#report-batches [data-batch="b-887"]') as HTMLElement));
    expect(order()).toEqual(["d-qa", "d-wip", "d-rev", "d-dev"]);
    act(() => fireEvent.click(document.querySelector("#report-more") as HTMLElement));
    act(() => fireEvent.change(document.querySelector("#report-order") as HTMLElement, { target: { value: "oldest" } }));
    expect(order()).toEqual(["d-dev", "d-rev", "d-wip", "d-qa"]);
  });

  test("selectStages sorts by ticket and keeps unknown times last", () => {
    const ledger = parseReports(REPORTS)!;
    const reports = reportsById(ledger);
    const stages = [...ledger.stages, { ...ledger.stages[0], dispatch_id: "d-x", at: "вчера" }];
    expect(selectStages(stages, reports, NO_FILTERS).at(-1)?.dispatch_id).toBe("d-x");
    expect(selectStages(stages, reports, { ...NO_FILTERS, sortBy: "ticket", descending: false })[0].ticket).toBe("#886");
  });

  test("the KPI cards are the server's figures in words", () => {
    renderReports();
    const card = (id: string) => document.querySelector(`#${id}`)!.textContent;
    expect(card("reports-kpi-roles")).toContain("4+ 2 в работе");
    expect(card("reports-kpi-roles")).toContain("2 ок · 1 риск · 1 блок");
    expect(card("reports-kpi-roles")).toContain("p50 45 мин / p95 50 мин");
    expect(card("reports-kpi-qa")).toContain("0 / 1");
    expect(card("reports-kpi-evidence")).toContain("4 / 4");
    expect(card("reports-kpi-gate")).toContain("1 блок");
    expect(card("reports-kpi-gate")).toContain("готово 0 · PR: 1 (#886)");
  });

  test("Evidence and chronology: the matrix, the QA runs, the results by role and the batch chronology", () => {
    const socket = renderReports();
    tab(/Evidence и хронология$/);
    expect(evidenceMarks()).toEqual(["✓✓✓✓··", "————··", "✓———··"]);
    expect(document.querySelector("#reports-qa-runs")!.textContent).toContain("qa-run-1.log");
    const roles = [...document.querySelectorAll("#reports-results-by-role [data-role]")].map((row) => row.getAttribute("data-role"));
    expect(roles).toEqual(["developer", "qa", "review"]);
    expect(socket.request("reports.timeline")).toMatchObject({ batch_id: "b-887" });
    answer(socket, "reports.timeline", TIMELINE);
    expect(document.querySelectorAll("#report-timeline .ds-rp-vtl-item").length).toBeGreaterThan(0);
    expect(socket.sent.filter((body) => body.type === "orchestration.snapshot")).toEqual([]);
  });

  test("the candidate card opens the drawer with Evidence, Quality and Readiness tabs from reports.*", () => {
    const socket = renderReports();
    tab(/Публикация и Release Gate$/);
    act(() => fireEvent.click(document.querySelector("#publish-open-candidate") as HTMLElement));
    const drawer = screen.getByRole("dialog", { name: /Кандидат · #887/ });
    expect([...within(drawer).getAllByRole("tab")].map((item) => item.textContent)).toEqual(["Evidence", "Качество", "Готовность"]);
    expect(drawer.querySelector("#candidate-evidence")!.textContent).toContain("Review");
    answer(socket, "reports.timeline", TIMELINE);
    expect(drawer.querySelector("#candidate-timeline")).not.toBeNull();
    act(() => fireEvent.click(within(drawer).getByRole("tab", { name: /Качество$/ })));
    expect([...drawer.querySelectorAll("#candidate-reports [data-dispatch]")].map((row) => row.getAttribute("data-dispatch")).sort()).toEqual(["d-dev", "d-qa", "d-rev"]);
    act(() => fireEvent.click(within(drawer).getByRole("tab", { name: /Готовность$/ })));
    expect(drawer.querySelector("#candidate-readiness [data-verdict]")!.textContent).toBe("Заблокировано");
    expect(drawer.querySelectorAll("#candidate-preflight [data-check]")).toHaveLength(5);
    expect(socket.sent.filter((body) => body.type === "orchestration.snapshot")).toEqual([]);
    act(() => fireEvent.click(within(drawer).getByRole("button", { name: "Закрыть" })));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  test("every report row carries its role icon and the QA lane words its steps", () => {
    renderReports();
    const rows = [...document.querySelectorAll("#report-list .ds-rp-stage")];
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((row) => row.querySelector(".ds-rp-role svg") !== null)).toBe(true);
    expect([...document.querySelectorAll("#qa-lane .ds-rp-step .ds-rp-pill")].map((pill) => pill.textContent)).toEqual(["Сбой", "Сбой"]);
  });

  test("the publication tab words every status and shows no title placeholder", () => {
    window.location.hash = "#/publish";
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: new ManualClock(), probeHealth: async () => false });
    render(
      <LanguageProvider>
        <App client={client} />
      </LanguageProvider>,
    );
    const socket = FakeSocket.last;
    act(() => socket.open());
    answer(socket, "reports.snapshot", REPORTS);
    expect(document.querySelector("#publish-verdict")?.textContent).toBe("Заблокировано");
    expect(content()).not.toContain("название");
    expect(content()).not.toMatch(/\b(unknown|missing|blocked|human only|match)\b/);
    const pills = [...document.querySelectorAll("#publish-preflight [data-check] .ds-rp-pill")].map((word) => word.textContent);
    expect(pills).toEqual(["Заблокировано", "Норма", "Заблокировано", "Норма", "Неизвестно"]);
  });

  test("the evidence matrix is a table with headers, and every cell says its state in words", () => {
    renderReports();
    tab(/Evidence и хронология$/);
    const table = screen.getByRole("table", { name: /Coverage по batch/ });
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Batch", "Dev", "Rev", "QA", "QA run", "Receipt", "Publish"]);
    const first = within(table).getAllByRole("row")[1]!;
    expect(within(first).getByRole("rowheader").textContent).toContain("#887");
    expect(within(first).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["есть", "есть", "есть", "есть", "впереди", "впереди"]);
  });

  test("the client does not recompute a cell the kernel marked stale", () => {
    const stale = { ...REPORTS, evidence: REPORTS.evidence.map((row) => ({ ...row, qa_run: "stale" })) };
    renderReports("", stale);
    tab(/Evidence и хронология$/);
    expect(evidenceMarks()).toEqual(["✓✓✓!··", "———!··", "✓——!··"]);
  });

  test("English labels come from the catalog", () => {
    renderReports("?lang=en");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Reports & publish");
    expect([...document.querySelectorAll("#reports-tabs .ds-pipe-label")].map((item) => item.textContent)).toEqual([
      "Role reports",
      "Publication and Release Gate",
      "Evidence and chronology",
    ]);
    expect(content()).toContain("report · error");
    expect(content()).toContain("Evidence completeness");
    expect(content()).not.toMatch(/Отчёты ролей|Полнота Evidence|Следующий шаг|в работе/);
  });
});

describe("the report body, QA log and route follow the language", () => {
  const ru: Translate = (text, values) => translate("ru", text, values);
  const en: Translate = (text, values) => translate("en", text, values);
  const ledger = parseReports(REPORTS)!;
  /** A report without checks and with a review: the texts a check list does not show. */
  const REVIEWED = {
    checks_run: [],
    review: {
      candidate_commit: "c0ffee1",
      standards: { severity: "warning", findings: [{ severity: "warning", summary: "s", evidence: "e" }] },
      spec: { severity: "clean", findings: [] },
    },
  };
  const lines = (log: string) =>
    log
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);

  beforeEach(() => {
    FakeSocket.reset();
    answered.clear();
  });

  test("the QA log keeps the TUI's Russian and is English in en", () => {
    const tui = (FACTS as string[]).slice(
      (FACTS as string[]).indexOf("попытки qa-lane: 1"),
      (FACTS as string[]).indexOf("FAILED tests/console/test_reports.py::test_kpi") + 1,
    );
    expect(lines(qaLogText(ledger, "d-qa", ru))).toEqual(tui);
    expect(lines(qaLogText(ledger, "d-qa", en))).toEqual([
      "qa-lane attempts: 1",
      "2026-11-08T11:40:00+00:00 · d-qa · collect: лог QA не найден",
      "qa-run-1.log · 2026-11-08T11:58:00+00:00 · d-qa · #887 · report: failed",
      "result: failed — 2 commands, 1 failed (pytest -q tests/console: exit 1)",
      "log tail (last 2 of 42 lines):",
      "E   assert 3 == 2",
      "FAILED tests/console/test_reports.py::test_kpi",
    ]);
    const bare = { ...ledger, qa_attempts: [], qa_runs: [{ ...ledger.qa_runs[0]!, dispatch_id: "", logged_at: "" }] };
    expect(qaLogText(bare, "", ru)).toContain("qa-run-1.log · время ? · без отчёта · #887 · отчёт: failed");
    expect(qaLogText(bare, "", en)).toContain("qa-run-1.log · time ? · no report · #887 · report: failed");
  });

  test("the report sections and the route keep Russian and are English in en", () => {
    const section = (translate: Translate, title: string) =>
      new Map(reportSectionLines(REVIEWED, translate)).get(title)!.map(([, line]) => line);
    expect(section(ru, "Checks")).toEqual(["проверки не запускались"]);
    expect(section(en, "Checks")).toEqual(["no checks were run"]);
    expect(section(ru, "Review")).toEqual(["candidate: c0ffee1", "standards · находок: 1", "  [warning] s: e", "spec · находок: 0"]);
    expect(section(en, "Review")).toEqual(["candidate: c0ffee1", "standards · findings: 1", "  [warning] s: e", "spec · findings: 0"]);
    const review = (translate: Translate) => new Map(reportSections(REVIEWED, translate)).get("Review");
    expect(review(ru)).toBe("candidate: c0ffee1\nstandards: warning, находок: 1\n  [warning] s: e\nspec: clean, находок: 0");
    expect(review(en)).toBe("candidate: c0ffee1\nstandards: warning, findings: 1\n  [warning] s: e\nspec: clean, findings: 0");
    const timeline = parseTimeline(TIMELINE)!;
    expect(roleFlowText(timeline, en)).toBe("developer → review → qa → developer");
    expect(roleFlowText({ ...timeline, role_flow: [] }, ru)).toBe("dispatch ещё не было");
    expect(roleFlowText({ ...timeline, role_flow: [] }, en)).toBe("no dispatches yet");
  });

  test("with ?lang=en the rendered report and QA log carry no Russian of their own", () => {
    renderReports("?lang=en", REPORTS, REVIEWED);
    const log = document.querySelector("#qa-log-tail pre")!.textContent!;
    expect(log).not.toMatch(/[а-яё]/i);
    expect(document.querySelector("#qa-lane-title")!.textContent).toContain("(2 attempts · qa-run-1.log)");
    const detail = document.querySelector("#report-detail")!.textContent!;
    expect(detail).toContain("no checks were run");
    expect(detail).toContain("standards · findings: 1");
    expect(detail).not.toContain("находок");
  });

  test("in Russian the rendered report and QA log are unchanged", () => {
    renderReports("", REPORTS, REVIEWED);
    const log = document.querySelector("#qa-log-tail pre")!.textContent!;
    expect(log).toBe("E   assert 3 == 2\nFAILED tests/console/test_reports.py::test_kpi");
    expect(document.querySelector("#qa-lane-title")!.textContent).toContain("(2 попытки · qa-run-1.log)");
    expect(document.querySelector("#qa-lane")!.textContent).toContain("лог QA не найден");
    const detail = document.querySelector("#report-detail")!.textContent!;
    expect(detail).toContain("проверки не запускались");
    expect(detail).toContain("standards · находок: 1");
  });
});
