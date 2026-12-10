import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import FACTS from "./fixtures/repo-map.json";
import TASK from "./fixtures/context-map.json";
import REPORTS from "./fixtures/reports.json";
import { FakeSocket, ManualClock, snapshotReply, jobReply, screenPage } from "./fake-socket";

const answered = new Set<unknown>();
beforeEach(() => { FakeSocket.reset(); answered.clear(); });

// Without a cached map the kernel derives no symbol kinds and no coverage.
const NO_MAP = { ...FACTS, map: null, symbol_kinds: null, coverage: null, derived_commit: null, general: null };
const BUILD = {
  command_id: "repo-map-build", title: "Построить Repo Map для показанного HEAD", section: "repo-map",
  reversibility: "reversible", reversibility_label: "✔ обратимо", needs_confirmation: false,
  confirmation_reason: null, typed_confirmation: null, read_only: false, inputs: ["commit"],
  plan_required: false, available: true,
};
const LEDGER = {
  ...REPORTS,
  batches: [
    { ...REPORTS.batches[0], batch_id: "batch-1", ticket: "#1412", title: "Repo Map по задаче", created_at: "2026-12-02T09:00:00+00:00" },
    { ...REPORTS.batches[1], batch_id: "batch-2", ticket: "#1409", created_at: "2026-12-01T09:00:00+00:00" },
  ],
};

function open() {
  window.location.hash = "#/repo-map";
  const clock = new ManualClock();
  const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket,
    timers: clock, probeHealth: async () => false });
  render(<LanguageProvider><App client={client} /></LanguageProvider>);
  const socket = FakeSocket.last;
  act(() => socket.open());
  act(() => socket.reply(snapshotReply(socket.request("home.snapshot").id)));
  catalog(socket);
  return { socket, clock };
}

/** Answer every unanswered catalog request of the section: a new HEAD remounts the panel. */
function catalog(socket: FakeSocket) {
  for (const asked of socket.sent.filter((body) => body.type === "job.catalog" && body.section === "repo-map" && !answered.has(body.id) && answered.add(body.id)))
    act(() => socket.reply({ v: 1, id: asked.id, type: "job.catalog", ok: true, section: "repo-map", commands: [BUILD],
      cancel_reason: "Отмена останавливает команду; уже внесённые изменения не откатываются." }));
}

function facts(socket: FakeSocket, value: unknown = FACTS) {
  act(() => socket.reply({ v: 1, id: socket.request("repo_map.snapshot").id,
    type: "repo_map.snapshot", ok: true, snapshot_id: 1, text: JSON.stringify(value),
    next: 1000, done: true, cached: true, age_seconds: 2 }));
  catalog(socket);
}

function ledger(socket: FakeSocket) {
  act(() => socket.reply(screenPage(socket.request("reports.snapshot").id, "reports.snapshot", JSON.stringify(LEDGER), { cached: true })));
}

function taskMap(socket: FakeSocket, value: unknown = TASK) {
  const { cached: _cached, age_seconds: _age, ...page } = screenPage(socket.request("context_package.map").id, "context_package.map", JSON.stringify(value));
  act(() => socket.reply(page));
}

const rows = () => [...document.querySelectorAll("#repo-list .ds-rm-row")].map((row) => [row.querySelector(".ds-rm-name")?.textContent, row.querySelector(".ds-rm-st")?.textContent]);
const starts = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "job.start");
const toTask = (socket: FakeSocket) => {
  act(() => fireEvent.click(within(document.querySelector("#repo-mode")!).getByRole("button", { name: "По задаче" })));
  ledger(socket);
};

test("the page keeps the three v4 tabs and the general banner reads the seedless map of HEAD", () => {
  const { socket } = open();
  facts(socket);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Repo Map");
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["1Файлы и символыхабы", "2RAG-память4 adr", "3Граф связей и хабы4"]);
  expect(document.querySelector("#repo-tracked")?.textContent).toBe("6 файлов · 3 .py");
  expect(document.querySelector("#repo-tier")?.textContent).toBe("tier: full");
  const tile = (id: string) => document.querySelector(`#repo-tile-${id}`)!.textContent;
  expect(tile("snapshot")).toContain("HEAD aaaaaaaa");
  expect(tile("snapshot")).toContain("без seeds");
  expect(tile("files")).toContain("4 из 5 разрешённых");
  expect(tile("edges")).toContain("1 import");
  expect(tile("edges")).toContain("high 1 · medium 2 · low 1");
  expect(tile("hub")).toContain("core.py");
  expect(tile("hub")).toContain("входящих 2");
  expect(tile("tokens")).toContain("512/4k");
  expect(tile("tokens")).toContain("—/1k");
  // No file list in the banner.
  expect(document.querySelector("#repo-banner .ds-rm-row")).toBeNull();
});

test("hubs rank files by distinct incoming files and the file shows coloured signatures and relations", () => {
  const { socket } = open();
  facts(socket);
  expect(rows()).toEqual([["core.py", "входящих 2"], ["cli.py", "входящих 1"], ["README.md", "входящих 0"], ["broken.py", "входящих 0"]]);
  const detail = document.querySelector("#repo-file")!;
  expect(detail.querySelector("h2")?.textContent).toBe("pkg/core.py");
  expect(detail.textContent).toContain("разобран");
  const lines = [...detail.querySelectorAll(".ds-rm-ce code")].map((code) => code.textContent);
  expect(lines).toEqual(["def load_config(path)", "class Settings"]);
  expect(detail.querySelector(".ds-rm-ce .ds-rm-syn-kw")?.textContent).toBe("def");
  expect(detail.querySelector(".ds-rm-ce .ds-rm-syn-fn")?.textContent).toBe("load_config");
  expect([...detail.querySelectorAll(".ds-rm-ce-kind")].map((kind) => kind.textContent)).toEqual(["function", "class"]);
  expect(detail.querySelector("#repo-relations")?.textContent).toContain("Исходящие (1)");
  expect(detail.querySelector("#repo-relations")?.textContent).toContain("Входящие (3)");
  act(() => fireEvent.click(within(detail.querySelector("#repo-relations")!).getAllByRole("button", { name: /pkg\/cli.py/ })[0]!));
  expect(document.querySelector("#repo-file h2")?.textContent).toBe("pkg/cli.py");
});

test("the search narrows the list; the tree folds folders; symbols carry the kernel's kinds", () => {
  const { socket } = open();
  facts(socket);
  act(() => fireEvent.change(screen.getByRole("searchbox", { name: "Поиск файла, пути или символа" }), { target: { value: "cli" } }));
  expect(rows().map(([name]) => name)).toEqual(["cli.py"]);
  act(() => fireEvent.change(screen.getByRole("searchbox", { name: "Поиск файла, пути или символа" }), { target: { value: "" } }));
  act(() => fireEvent.click(screen.getByRole("button", { name: "Дерево" })));
  expect(rows()).toEqual([["pkg/", "3"], ["core.py", "разобран"], ["cli.py", "разобран"], ["broken.py", "ошибка синтаксиса"], ["README.md", "разобран"]]);
  act(() => fireEvent.click(screen.getByRole("button", { name: "pkg/" })));
  expect(screen.getByRole("button", { name: "pkg/" }).getAttribute("aria-expanded")).toBe("false");
  expect(rows().map(([name]) => name)).toEqual(["pkg/", "README.md"]);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Символы" })));
  expect(rows()).toEqual([["def load_config(path)", "function · core.py"], ["class Settings", "class · core.py"], ["def main(argv)", "function · cli.py"]]);
  act(() => fireEvent.click(screen.getByRole("button", { name: /def main/ })));
  expect(document.querySelector("#repo-file h2")?.textContent).toBe("pkg/cli.py");
});

test("«По задаче» reads the Context Package map of the batch: seeds, graph steps and the files left out", () => {
  const { socket } = open();
  facts(socket);
  expect(socket.sent.some((body) => body.type === "context_package.map")).toBe(false);
  toTask(socket);
  // The ticket title is the tracker's; a batch whose title is unknown shows none.
  expect([...document.querySelectorAll("#repo-task option")].map((option) => option.textContent)).toEqual([
    "#1412 · Repo Map по задаче · batch-1 · В работе", "#1409 · batch-2 · В работе"]);
  expect(socket.request("context_package.map")).toMatchObject({ batch: "batch-1" });
  expect(socket.request("context_package.map")).not.toHaveProperty("force");
  taskMap(socket);
  expect([...document.querySelectorAll("#repo-list .ds-rm-grp")].map((group) => group.textContent)).toEqual(["Seeds · шаг 01", "1 шаг по графу3", "Не вошли в карту4"]);
  expect(rows()).toEqual([
    ["a.py", "seed · изменён в batch"],
    ["b.py", "import ← a.py · high"],
    ["c.py", "name-ref ← a.py · medium"],
    ["d.py", "ambig ← a.py · low"],
    ["big.py", "не хватило бюджета токенов"],
    ["huge.py", "нет пути от seeds"],
    ["lone.py", "вне графа пакета"],
    ["far.py", "за глубиной графа · c.py"],
  ]);
  const tile = (id: string) => document.querySelector(`#repo-tile-${id}`)!.textContent;
  expect(tile("seeds")).toContain("2 seeds задачи");
  expect(tile("seeds")).toContain("batch 1");
  expect(tile("seeds")).toContain("RAG 1");
  expect(tile("scope")).toContain("4 в карте · 3 вне");
  expect(tile("depth")).toContain("BFS ≤ 2");
  expect(tile("depth")).toContain("шаг 0: 1 · шаг 1: 3");
  expect(tile("compare")).toContain("−368 tok · +1 файл.");
  // The Repo Map's own tokens against its limit, the symbol graph against the package budget.
  expect(tile("tokens")).toContain(`Map${(3900).toLocaleString("ru")}/4k`);
  expect(tile("tokens")).toContain("symbol_graph144/80k");
  expect(tile("tokens")).toContain("59/1k");
  expect(tile("tokens")).toContain(`≤ ${(80000).toLocaleString("ru")}`);
  expect(document.querySelector("#repo-place")?.textContent).toBe("в карте задачи · шаг 0 · seed · изменён в batch");
  expect(document.querySelector("#repo-file")?.textContent).toContain("Файла нет в общей карте HEAD");
  act(() => fireEvent.click(screen.getByRole("button", { name: "lone.py" })));
  expect(document.querySelector("#repo-place")?.textContent).toBe("вне карты · вне графа пакета");
  expect(screen.getAllByRole("tab")[0]!.textContent).toBe("1Файлы и символы#1412 · 4");
});

test("«По задаче» of a package without the Repo Map's reasons counts every policy-allowed file outside the map", () => {
  const { socket } = open();
  facts(socket);
  toTask(socket);
  taskMap(socket, {
    ...TASK,
    selection: { ...TASK.selection, budget_excluded: null, unreachable: null },
    excluded: TASK.excluded.filter((item) => item.reason === "no-path"),
    budgets: { ...TASK.budgets, repo_map_tokens: null, package_max_tokens: null },
  });
  const tile = (id: string) => document.querySelector(`#repo-tile-${id}`)!.textContent;
  // policy_allowed 7 − included 4, not the one `no-path` file the list still names.
  expect(tile("scope")).toContain("4 в карте · 3 вне");
  expect(tile("tokens")).toContain("Map—/4k");
  expect(tile("tokens")).toContain("symbol_graph144/—");
  expect(tile("tokens")).toContain("потолок Context Package не задан");
});

test("the mode switch keeps the chosen task, and another task asks for its own map", () => {
  const { socket } = open();
  facts(socket);
  toTask(socket);
  taskMap(socket);
  act(() => fireEvent.change(screen.getByRole("combobox", { name: "Задача для Repo Map" }), { target: { value: "batch-2" } }));
  expect(socket.request("context_package.map")).toMatchObject({ batch: "batch-2" });
  act(() => socket.reply({ v: 1, id: socket.request("context_package.map").id, type: "context_package.map", ok: false, error: { code: "not_found", message: "batch-2" } }));
  expect(document.querySelector("#repo-dash [role=alert]")?.textContent).toBe("У batch нет Context Package с картой");
  act(() => fireEvent.click(within(document.querySelector("#repo-mode")!).getByRole("button", { name: "Общий" })));
  expect(document.querySelector("#repo-tile-snapshot")).not.toBeNull();
  act(() => fireEvent.click(within(document.querySelector("#repo-mode")!).getByRole("button", { name: "По задаче" })));
  expect((screen.getByRole("combobox", { name: "Задача для Repo Map" }) as HTMLSelectElement).value).toBe("batch-2");
  expect(socket.request("context_package.map")).toMatchObject({ batch: "batch-2" });
});

test("«Перестроить HEAD» runs repo-map-build for the displayed HEAD only after the confirmation", () => {
  const { socket } = open();
  facts(socket, NO_MAP);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Перестроить HEAD" })));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("offline parser bundle");
  act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Отмена" })));
  expect(starts(socket)).toHaveLength(0);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Перестроить HEAD" })));
  act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Запустить" })));
  const request = socket.request("job.start");
  expect(request).toMatchObject({ command_id: "repo-map-build", values: { commit: "a".repeat(40) }, confirmed: true });
  // A degraded build is not cached: its stdout is shown for the same HEAD.
  const built = { ...FACTS.map, tier: "minimal", parser: "path-only", files: [{ path: "new.py" }], edges: [], diagnostics: [], estimated_tokens: 8 };
  act(() => socket.reply(jobReply(request.id, "job.start", { id: "map-1", command_id: "repo-map-build", done: true,
    phase: "completed", returncode: 0, output: [{ channel: "stdout", text: JSON.stringify(built) }], cursor: 1 })));
  facts(socket, NO_MAP);
  expect(rows().map(([name]) => name)).toEqual(["new.py"]);
  expect(document.querySelector("#repo-tier")?.textContent).toContain("tier: minimal");
});

test("a changed HEAD drops an open build confirmation", () => {
  const { socket } = open();
  facts(socket);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Перестроить HEAD" })));
  expect(screen.getByRole("dialog")).toBeTruthy();
  act(() => fireEvent.click(screen.getByRole("button", { name: "Обновить" })));
  facts(socket, { ...NO_MAP, head: "b".repeat(40) });
  catalog(socket);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(starts(socket)).toHaveLength(0);
});

test("a truncated or failed build is an explicit error and never becomes a map", () => {
  const { socket } = open();
  facts(socket, NO_MAP);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Перестроить HEAD" })));
  act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Запустить" })));
  act(() => socket.reply(jobReply(socket.request("job.start").id, "job.start", { id: "map-1",
    command_id: "repo-map-build", done: true, phase: "completed", returncode: 0, truncated: true,
    output: [{ channel: "stdout", text: JSON.stringify(FACTS.map) }], cursor: 1 })));
  facts(socket, NO_MAP);
  expect(document.querySelector(".ds-alert[data-code]")?.getAttribute("data-code")).toBe("truncated");
  expect(rows()).toEqual([]);
});

test("without a map for HEAD the latest cached map shows, marked stale, with Rebuild", () => {
  const { socket } = open();
  const stale = { ...FACTS.map, commit: "0123456789abcdef0123456789abcdef01234567" };
  // The kernel derives the kinds and the coverage from the stale map and names its commit.
  facts(socket, { ...NO_MAP, stale_map: stale, symbol_kinds: FACTS.symbol_kinds, coverage: FACTS.coverage, derived_commit: stale.commit });
  const banner = document.querySelector("#repo-stale") as HTMLElement;
  expect(banner.textContent).toContain("устарела для HEAD");
  expect(banner.textContent).toContain("0123456789ab");
  act(() => fireEvent.click(within(banner).getByRole("button", { name: "Перестроить" })));
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(rows().map(([name]) => name)).toContain("core.py");
  const cover = document.querySelector("#repo-coverage")!;
  expect(cover.textContent).toContain(`${"карта"} 0123456789ab`);
  expect([...cover.querySelectorAll(".ds-rm-cov-cell b")].map((cell) => cell.textContent)).toEqual(
    [FACTS.coverage.source, FACTS.coverage.docs, FACTS.coverage.tests, FACTS.coverage.excluded].map(String));
  expect([...document.querySelectorAll("#repo-file .ds-rm-ce-kind")].map((kind) => kind.textContent)).toEqual(["function", "class"]);
});

test("kinds and coverage named for a commit other than the shown map are refused", () => {
  const { socket } = open();
  const stale = { ...FACTS.map, commit: "0123456789abcdef0123456789abcdef01234567" };
  facts(socket, { ...NO_MAP, stale_map: stale, symbol_kinds: FACTS.symbol_kinds, coverage: FACTS.coverage, derived_commit: FACTS.head });
  expect(document.querySelector(".ds-alert[data-code]")).not.toBeNull();
  expect(document.querySelector("#repo-stale")).toBeNull();
});

test("a paged snapshot is assembled before display and an expired page is an explicit error", () => {
  const { socket } = open();
  const text = JSON.stringify(FACTS);
  act(() => socket.reply({ v: 1, id: socket.request("repo_map.snapshot").id, type: "repo_map.snapshot", ok: true,
    snapshot_id: 42, text: text.slice(0, 100), next: 100, done: false, cached: false, age_seconds: 0 }));
  expect(socket.request("snapshot.page")).toMatchObject({ snapshot_id: 42, offset: 100 });
  expect(document.querySelector("#repo-list")).toBeNull();
  act(() => socket.reply({ v: 1, id: socket.request("snapshot.page").id, type: "snapshot.page", ok: true,
    text: text.slice(100), next: text.length, done: true }));
  expect(rows()).toHaveLength(4);
  act(() => fireEvent.click(screen.getByRole("button", { name: "Обновить" })));
  act(() => socket.reply({ v: 1, id: socket.request("repo_map.snapshot").id, type: "repo_map.snapshot", ok: false,
    error: { code: "snapshot_expired", message: "expired" } }));
  expect(document.querySelector(".ds-alert[data-code]")?.getAttribute("data-code")).toBe("snapshot_expired");
});

test("reconnect asks for the snapshot again and never replays a build", () => {
  const { socket, clock } = open();
  facts(socket);
  act(() => socket.close());
  act(() => clock.advance(500));
  const next = FakeSocket.last;
  act(() => next.open());
  expect(next.request("repo_map.snapshot")).toMatchObject({ force: false });
  expect(starts(next)).toHaveLength(0);
});

test("RAG memory lists the indexed documents with a literal filter and the policy sources", () => {
  const { socket } = open();
  facts(socket);
  act(() => fireEvent.click(screen.getByRole("tab", { name: /RAG-память/ })));
  const pointers = document.querySelector("#repo-memory-pointers")!;
  expect(pointers.querySelectorAll(".ds-rm-ptr")).toHaveLength(4);
  expect(document.querySelector("#repo-memory-count")?.textContent).toBe("4 / 4");
  act(() => fireEvent.change(screen.getByRole("searchbox", { name: "Литеральный фильтр указателей" }), { target: { value: "console" } }));
  expect([...pointers.querySelectorAll(".ds-rm-ptr b")].map((b) => b.textContent)).toEqual(["ADR 0009 · Harness Console"]);
  const sources = [...document.querySelectorAll("#repo-memory-sources .ds-rm-src")].map((tile) => [tile.getAttribute("data-source"), tile.querySelector(".ds-rm-pill")?.textContent]);
  expect(sources[0]).toEqual(["adr", "4 adr"]);
  expect(sources[1]).toEqual(["glossary", "выкл"]);
  expect(document.querySelector("#repo-memory-cli")?.textContent).toContain('harness memory search . "console"');
});

test("the graph filters edges by confidence, a node selects its file and Open returns to the file", () => {
  const { socket } = open();
  facts(socket);
  act(() => fireEvent.click(screen.getByRole("tab", { name: /Граф связей/ })));
  expect(document.querySelectorAll("#repo-edges tbody tr")).toHaveLength(4);
  act(() => fireEvent.click(screen.getByRole("button", { name: "med 2" })));
  expect(document.querySelectorAll("#repo-edges tbody tr")).toHaveLength(2);
  // A node is named by its SVG <title> (the full path), which jsdom does not compute.
  const node = () => document.querySelector('#repo-graph [role=button][data-path="pkg/cli.py"]')!;
  act(() => fireEvent.click(node()));
  expect(node().getAttribute("aria-pressed")).toBe("true");
  expect(node().querySelector("title")?.textContent).toBe("pkg/cli.py");
  expect(document.querySelectorAll("#repo-edges tr.ds-rm-hi")).toHaveLength(2);
  const diagnostics = document.querySelector("#repo-hubs")!;
  expect(diagnostics.textContent).toContain("pkg/broken.py · syntax_error");
  act(() => fireEvent.click(within(diagnostics as HTMLElement).getByRole("button", { name: "Открыть →" })));
  expect(screen.getByRole("tab", { name: /Файлы и символы/ }).getAttribute("aria-selected")).toBe("true");
  expect(document.querySelector("#repo-file h2")?.textContent).toBe("pkg/broken.py");
  expect(document.querySelector("#repo-file")?.textContent).toContain("AST не построен");
});
