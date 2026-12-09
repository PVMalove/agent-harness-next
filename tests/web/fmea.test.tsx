/* The FMEA route (v4 R9) over the fmea.snapshot fixture: the summary cards, the three pill tabs,
   the catalog with its domain chips, search and card, the trigger feed with its jump to the card
   and an honest empty journal, the integrity checks with their fix and the domain bars that
   filter the catalog. The page only copies commands: it never starts a job. */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import FMEA from "./fixtures/fmea-snapshot.json";

const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

function renderFmea(snapshot: unknown = FMEA) {
  window.location.hash = "#/fmea";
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
  const answer = (value: unknown = snapshot) => {
    for (const body of socket.sent.filter((sent) => sent.type === "fmea.snapshot" && !sent.answered)) {
      body.answered = true;
      act(() => socket.reply(screenPage(body.id, "fmea.snapshot", JSON.stringify(value))));
    }
  };
  answer();
  return { socket, answer };
}

const $ = (selector: string) => document.querySelector(selector) as HTMLElement;
const $$ = (selector: string) => [...document.querySelectorAll<HTMLElement>(selector)];
const open = (name: RegExp) => act(() => fireEvent.click(screen.getByRole("tab", { name })));

describe("the FMEA route (v4 R9)", () => {
  beforeEach(() => FakeSocket.reset());

  test("reads the paged fmea.snapshot and shows the summary cards and three tabs", () => {
    const { socket } = renderFmea();
    expect(socket.sent.filter((sent) => sent.type === "fmea.snapshot")).toHaveLength(1);
    expect($("#fmea-kpi-catalog").textContent).toContain("6");
    expect($("#fmea-kpi-catalog").textContent).toContain("ids.py синхр.");
    expect($("#fmea-kpi-tests").textContent).toContain(`${FMEA.integrity.tests.found} / ${FMEA.integrity.tests.total}`);
    expect($("#fmea-kpi-db").textContent).toContain("Устарел");
    expect($("#fmea-kpi-db").textContent).toContain("67 строк");
    expect($("#fmea-kpi-budget").textContent).toContain("до 2");
    expect($("#fmea-kpi-budget").textContent).toContain("3-й сбой");
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "1Каталог отказов6",
      "2Контур срабатываний и RCAADR 0046",
      "3Целостность и команды3/4",
    ]);
    expect($("#fmea-note").textContent).toBe("catalog.toml · 6 записей");
  });

  test("the catalog lists every entry, filters by domain and search and shows the selected card", () => {
    renderFmea();
    expect($$("#fmea-list [data-fmea]").map((row) => row.dataset.fmea)).toEqual(FMEA.entries.map((entry) => entry.title));
    expect($("#fmea-detail").dataset.fmea).toBe("git-timeout");
    expect($("#fmea-recovery").textContent).toContain(FMEA.entries[0]!.recovery);
    expect($("#fmea-copy-pytest").dataset.copy).toBe(FMEA.entries[0]!.pytest_command);
    expect($("#fmea-copy-show").dataset.copy).toBe("harness fmea show git-timeout");
    expect($("#fmea-copy-id").dataset.copy).toBe(`FMEA: ${FMEA.entries[0]!.id} (git-timeout)`);

    act(() => fireEvent.click($('[data-domain="hooks"]')));
    expect($$("#fmea-list [data-fmea]").map((row) => row.dataset.fmea)).toEqual(["hook-branch-name"]);
    expect($("#fmea-detail").dataset.fmea).toBe("hook-branch-name");
    expect($("#fmea-detail").textContent).toContain("branch-name");

    act(() => fireEvent.click($('[data-domain="all"]')));
    act(() => fireEvent.change($("#fmea-search"), { target: { value: "QA_EVIDENCE" } }));
    expect($$("#fmea-list [data-fmea]").map((row) => row.dataset.fmea)).toEqual(["qa-evidence-missing"]);
    act(() => fireEvent.change($("#fmea-search"), { target: { value: "nothing-like-this" } }));
    expect($("#fmea-list").textContent).toContain("Записи по запросу не найдены.");
  });

  test("the arrow keys move the selection through the list", () => {
    renderFmea();
    const first = $('[data-fmea="git-timeout"]');
    act(() => fireEvent.keyDown(first, { key: "ArrowDown" }));
    expect($("#fmea-detail").dataset.fmea).toBe("hook-branch-name");
    expect(document.activeElement).toBe($('#fmea-list [data-fmea="hook-branch-name"]'));
    act(() => fireEvent.keyDown(document.activeElement!, { key: "End" }));
    expect($("#fmea-detail").dataset.fmea).toBe("dispatch-not-sendable");
  });

  test("the trigger feed shows attempts and outcomes and opens the card of a catalog failure mode", () => {
    renderFmea();
    open(/Контур срабатываний/);
    expect($("#fmea-journal").textContent).toBe("журнал · 10 строк");
    const rows = $$("#fmea-trigger-list [data-trigger]");
    expect(rows.map((row) => row.dataset.outcome)).toEqual(["stopped", "stopped", "open", "recovered", "recovered"]);
    expect(rows[0]!.textContent).toContain("3-е появление");
    expect(rows[0]!.textContent).toContain("b-1417-console");
    expect(rows[0]!.textContent).toContain("Остановка → RCA");
    // The coordinator failure mode is not in this catalog slice: its row cannot open a card.
    expect((rows[0] as HTMLButtonElement).disabled).toBe(true);
    // An error without FMEA stops at once (ADR 0046): its own row, no card to open.
    expect(rows[1]!.dataset.trigger).toBe("no-fmea");
    expect(rows[1]!.textContent).toContain("Ошибка без FMEA");
    expect(rows[1]!.textContent).toContain("без FMEA:");
    expect(rows[1]!.textContent).toContain("d-1417-dev-1");
    expect(rows[1]!.textContent).toContain("harness · doctor · HarnessError");
    expect((rows[1] as HTMLButtonElement).disabled).toBe(true);
    expect(rows[2]!.textContent).toContain("Попытка 1/2");
    act(() => fireEvent.click(rows[2]!));
    expect(screen.getByRole("tab", { name: /Каталог отказов/ }).getAttribute("aria-selected")).toBe("true");
    expect($("#fmea-detail").dataset.fmea).toBe("hook-branch-name");
  });

  test("the coverage map counts the catalog, the tests and the feed per area", () => {
    renderFmea();
    open(/Контур срабатываний/);
    const card = (area: string) => $(`#fmea-coverage [data-area="${area}"]`).textContent;
    expect(card("hooks")).toContain("1 запись");
    expect(card("hooks")).toContain("тесты 1/1");
    expect(card("hooks")).toContain("2 кодов хуков с FMEA, 2 без сценария");
    expect(card("context")).toContain("2 записи");
    expect(card("orchestration")).toContain("срабатываний в ленте: 0");
    expect(card("outside")).toContain("вне каталога");
    expect(card("outside")).toContain("остановок в ленте: 1");
  });

  test("an absent journal and an empty one are said so, never filled", () => {
    const absent = clone(FMEA);
    absent.triggers = [];
    absent.journal = { ...absent.journal, state: "absent", lines: 0 };
    renderFmea(absent);
    open(/Контур срабатываний/);
    expect($("#fmea-trigger-list")).toBeNull();
    expect($("#fmea-journal").textContent).toBe("журнал не создан");
    expect($("#fmea-triggers-empty").textContent).toContain("Журнал срабатываний FMEA ещё не создан");
    expect($("#fmea-triggers-empty").textContent).toContain(".harness/.sandboxes/logs/fmea-triggers.jsonl");
  });

  test("a present journal without triggers says it holds none", () => {
    const empty = clone(FMEA);
    empty.triggers = [];
    renderFmea(empty);
    open(/Контур срабатываний/);
    expect($("#fmea-triggers-empty").textContent).toContain("В журнале нет срабатываний FMEA");
  });

  test("the integrity tab reports the four checks with the fix of a stale index", () => {
    renderFmea();
    open(/Целостность/);
    expect($$("#fmea-integrity [data-check]").map((row) => `${row.dataset.check}:${row.dataset.tone}`)).toEqual([
      "catalog:ok",
      "ids:ok",
      "db:warn",
      "tests:ok",
    ]);
    expect($("#fmea-verdict").dataset.tone).toBe("warn");
    expect($("#fmea-verdict").textContent).toContain("python scripts/fmea_catalog.py db");
    expect($$("#fmea-commands [data-command]").map((row) => row.dataset.command)).toEqual(["show", "db", "new", "check", "suite"]);
    expect($('[data-command="suite"] code').textContent).toBe(".harness/.venv/bin/python -m pytest -q -m fmea");
    expect($("#fmea-preview").textContent).toContain(`FMEA: ${FMEA.entries[0]!.id} (git-timeout)`);
  });

  test("all four checks passed read as one verdict", () => {
    const clean = clone(FMEA);
    clean.integrity.db.state = "built";
    renderFmea(clean);
    open(/Целостность/);
    expect($("#fmea-verdict").dataset.tone).toBe("ok");
    expect($("#fmea-verdict").textContent).toContain("Все 4 проверки целостности пройдены");
    expect(screen.getByRole("tab", { name: /Целостность/ }).textContent).toContain("4/4");
  });

  test("a domain bar filters the catalog", () => {
    renderFmea();
    open(/Целостность/);
    act(() => fireEvent.click($('[data-jump-domain="tooling"]')));
    expect(screen.getByRole("tab", { name: /Каталог отказов/ }).getAttribute("aria-selected")).toBe("true");
    expect($('[data-domain="tooling"]').getAttribute("aria-pressed")).toBe("true");
    expect($$("#fmea-list [data-fmea]").map((row) => row.dataset.fmea)).toEqual(["stats-repo-not-git"]);
  });

  test("«Проверить каталог» rebuilds the snapshot; no command ever starts a job", () => {
    const { socket } = renderFmea();
    act(() => fireEvent.click($("#fmea-refresh")));
    const reads = socket.sent.filter((sent) => sent.type === "fmea.snapshot");
    expect(reads).toHaveLength(2);
    expect(reads[1]!.force).toBe(true);
    for (const tab of [/Контур/, /Целостность/]) open(tab);
    for (const button of $$("#fmea-commands button")) act(() => fireEvent.click(button));
    expect(socket.sent.some((sent) => sent.type === "job.start")).toBe(false);
  });

  test("a refused read is named with a retry", () => {
    const { socket } = renderFmea(null);
    expect($('[role="alert"][data-code="invalid"]')).not.toBeNull();
    expect(socket.sent.filter((sent) => sent.type === "fmea.snapshot")).toHaveLength(1);
  });
});
