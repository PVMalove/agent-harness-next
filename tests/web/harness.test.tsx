import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { category, classWord, projectPath } from "../../harness/console/frontend/src/harness/model";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import {
  CANCEL_REASON,
  COMMANDS,
  FakeSocket,
  HARNESS_OVERVIEW,
  MAINTENANCE,
  ManualClock,
  answerHarness,
  jobReply,
} from "./fake-socket";

const CLEANUP = {
  ...COMMANDS[1],
  command_id: "cleanup-apply",
  title: "Очистка .harness (soft): применить",
  typed_confirmation: null,
  plan_required: true,
};
const CLEANUP_HARD = { ...CLEANUP, command_id: "cleanup-hard-apply", title: "Очистка .harness (hard): применить", typed_confirmation: "HARD" };
const REMOVE = {
  ...COMMANDS[1],
  command_id: "worktree-remove",
  title: "Удалить worktree",
  typed_confirmation: null,
  inputs: ["worktree"],
};
const UNAVAILABLE = { ...COMMANDS[0], command_id: "verify", title: "Полная проверка (verify)", available: false };
const INTEGRATIONS = [
  { name: "Claude Code", kind: "runtime", status: "current", cli: true, detail: ".harness/adapters/claude/settings.json" },
  { name: "Codex", kind: "runtime", status: "outdated", cli: false, detail: ".harness/adapters/codex/config.toml" },
  { name: "Gemini", kind: "runtime", status: "current", cli: true, detail: ".harness/adapters/gemini_worker.py" },
  { name: "Antigravity", kind: "runtime", status: "current", cli: true, detail: ".harness/adapters/antigravity_worker.py" },
  { name: "GitHub", kind: "tracker", status: "current", cli: true, detail: "github.com/owner/repo" },
];
const ADAPTERS = [
  { path: ".harness/adapters/claude/settings.json", status: "current", problem: null },
  { path: ".harness/adapters/codex/config.toml", status: "outdated", problem: "locally changed adapter" },
];

function renderHarness(overview: unknown = HARNESS_OVERVIEW, language = "") {
  window.location.hash = `#/harness${language}`;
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
  for (const catalog of socket.sent.filter((body) => body.type === "job.catalog")) {
    act(() =>
      socket.reply({
        v: 1,
        id: catalog.id,
        type: "job.catalog",
        ok: true,
        commands: [...COMMANDS, CLEANUP, CLEANUP_HARD, REMOVE, UNAVAILABLE],
        cancel_reason: CANCEL_REASON,
      }),
    );
  }
  act(() => answerHarness(socket, overview));
  return { socket };
}

const $ = (selector: string) => document.querySelector(selector) as HTMLElement;
const open = (name: RegExp) => act(() => fireEvent.click(screen.getByRole("tab", { name })));

describe("the Harness route (v4 R10)", () => {
  beforeEach(() => FakeSocket.reset());

  test("shows a single mascot loader while loading harness.overview and requests job.catalog once", () => {
    window.location.hash = "#/harness";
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
    expect(document.querySelectorAll("[data-loading]")).toHaveLength(1);
    expect(document.querySelectorAll(".ds-loading-mascot")).toHaveLength(1);
    expect(document.getElementById("harness-loading")).not.toBeNull();
    expect(socket.sent.filter((body) => body.type === "job.catalog")).toHaveLength(1);

    act(() => answerHarness(socket));
    expect(document.getElementById("harness-loading")).toBeNull();
    expect(socket.sent.filter((body) => body.type === "job.catalog")).toHaveLength(1);
  });

  test("summary cards, three pill tabs and the overview islands from harness.overview", () => {
    const { socket } = renderHarness({ ...HARNESS_OVERVIEW, integrations: INTEGRATIONS, adapters: ADAPTERS });
    expect(socket.request("harness.overview")).toMatchObject({ force: false });
    // The catalog is asked once, by the command panel; the page's list only listens.
    expect(socket.sent.filter((body) => body.type === "job.catalog")).toHaveLength(1);
    expect([...$("#harness-kpis").querySelectorAll(".ds-hx-kpi-top > span:first-child")].map((label) => label.textContent)).toEqual([
      "Установлен пакет",
      "Runtime store",
      "Скиллы и файлы",
      "Очистка и worktree",
    ]);
    expect($("#harness-installed").textContent).toBe("2.0.0");
    expect($("#harness-kpi-package").textContent).toContain("доступно 2.0.1");
    expect($("#harness-kpi-store").textContent).toContain("ledger v3");
    expect($("#harness-kpi-cleanup").textContent).toContain("2.0 KiB");
    expect($("#harness-kpi-cleanup").textContent).toContain("hard +2.0 KiB · 2 wt");
    expect(screen.getAllByRole("tab").map((tab) => tab.querySelector(".ds-pipe-label")?.textContent)).toEqual([
      "Обзор и контур",
      "Инфраструктура",
      "Обслуживание и команды",
    ]);
    expect(screen.getByRole("tab", { name: /Обзор и контур/ }).textContent).toContain("3 сигнала");
    expect(screen.getByRole("tab", { name: /Обслуживание/ }).textContent).toContain("2.0 KiB");
    const rows = [...$("#harness-install").querySelectorAll(".ds-hx-item")];
    expect(rows.map((row) => row.querySelector("b")?.textContent)).toEqual(["Harness package", "Skills snapshot", "Managed files", "Runtime store", "harness.lock"]);
    expect(rows.map((row) => row.querySelector(".ds-hx-pill")?.textContent)).toEqual(["Устарело", "Расхождение", "Норма", "file-ledger", "Норма"]);
    expect($("#harness-capabilities").textContent).toBe("engineering-suite");
    expect([...$("#harness-usage").querySelectorAll(".ds-hx-usage-tile b")].map((tile) => tile.textContent)).toEqual(["4", "12", "9", "3"]);
    expect($("#harness-related")).toBeNull();
    const loop = $("#harness-loop");
    expect([...loop.querySelectorAll(".ds-hx-node-title")].map((node) => node.textContent)).toEqual([
      "Python policy", "IPC протокол", "Rust runtime", "SQLite WAL", "Supervisor", "Audit chain",
    ]);
    expect(loop.querySelector("svg")?.getAttribute("aria-label")).toContain("Audit chain: 12 записей");
    expect(loop.textContent).toContain("cutover не выполнен");
  });

  test("runtime-store distinguishes ledger format v4 from runtime.db schema v9", () => {
    renderHarness({
      ...HARNESS_OVERVIEW,
      store: { ...HARNESS_OVERVIEW.store!, authority: "runtime-store", schema: 4, db_schema: 9, cutover_at: "2026-11-05T10:00:00Z" },
      integrations: INTEGRATIONS,
      adapters: ADAPTERS,
    });
    expect($("#harness-kpi-store").textContent).toContain("DB v9");
    expect($("#harness-kpi-store").textContent).toContain("ledger v4");
    expect($("#harness-loop").textContent).toContain("DB v9 · ledger v4");
    open(/Инфраструктура/);
    const cells = Object.fromEntries(
      [...$("#harness-runtime").querySelectorAll(".ds-hx-kv-cell")].map((cell) => [
        cell.querySelector("dt")?.textContent,
        cell.querySelector("dd")?.textContent,
      ]),
    );
    expect(cells["Ledger format"]).toBe("v4");
    expect(cells["DB schema"]).toBe("v9");
  });

  test("the attention signals lead to the command, the update screen and the adapters", () => {
    renderHarness({ ...HARNESS_OVERVIEW, integrations: INTEGRATIONS, adapters: ADAPTERS });
    const attention = $("#harness-attention");
    expect([...attention.querySelectorAll("[data-signal]")].map((row) => row.querySelector("b")?.textContent)).toEqual([
      "Расхождение скиллов · 0",
      "Доступна версия 2.0.0 → 2.0.1",
      "Codex · Устарело",
    ]);
    expect(within(attention).getByText(".harness/adapters/codex/config.toml · locally changed adapter")).toBeTruthy();
    expect(within(attention).getByRole("link", { name: /Обновить/ }).getAttribute("href")).toBe("#/update-harness");
    act(() => fireEvent.click(within(attention).getByRole("button", { name: /Адаптеры/ })));
    expect(screen.getByRole("tab", { name: /Инфраструктура/ }).getAttribute("aria-selected")).toBe("true");
    open(/Обзор и контур/);
    act(() => fireEvent.click(within($("#harness-attention")).getByRole("button", { name: /diff/ })));
    expect(screen.getByRole("tab", { name: /Обслуживание/ }).getAttribute("aria-selected")).toBe("true");
    expect((document.querySelector("#harness-command-query") as HTMLInputElement).value).toBe("diff");
    expect([...document.querySelectorAll("#harness-commands [data-command]")].map((row) => row.getAttribute("data-command"))).toEqual(["diff"]);
  });

  test("the cleanup plan: soft and hard sizes, categories, project paths, skips and worktrees", () => {
    renderHarness();
    open(/Обслуживание/);
    const panel = $("#harness-maintenance");
    expect($("#harness-plan-size").textContent).toBe("2.0 KiB");
    expect(within(panel).getByText(".harness/.sandboxes/runs/tests/old")).toBeTruthy();
    expect(within(panel).getByText(/\.harness\/\.sandboxes\/runs\/qa\/new \(активные данные или моложе 24 ч\)/)).toBeTruthy();
    expect($("#worktree-count").textContent).toBe("Worktree · 2 (можно удалить: 1)");
    expect(within(panel).getByText(/есть незакоммиченные изменения/)).toBeTruthy();
    const button = (name: string) => within(panel).getByRole("button", { name }) as HTMLButtonElement;
    expect(button("Удалить… issue-1-done").disabled).toBe(false);
    // A protected worktree's button names what it shows, with the reason as its title.
    expect(button("Защищён issue-2-live").disabled).toBe(true);
    expect(button("Защищён issue-2-live").title).toBe("есть незакоммиченные изменения");
    act(() => fireEvent.click(within(panel).getByRole("button", { name: /^Hard/ })));
    expect($("#harness-plan-size").textContent).toBe("4.0 KiB");
    act(() => fireEvent.click(within(panel).getByRole("button", { name: "Скрыть пути" })));
    expect($("#harness-plan")).toBeNull();
    expect($("#harness-plan-digest").textContent).toContain("bbbbbbbbbbbb…");
  });

  test("Очистить opens the server confirmation bound to the digest of the shown plan", () => {
    const { socket } = renderHarness();
    open(/Обслуживание/);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Очистить (soft)…" })));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(CLEANUP.confirmation_reason!)).toBeTruthy();
    act(() => fireEvent.click(within(dialog).getByRole("button", { name: "Запустить" })));
    expect(socket.request("job.start")).toMatchObject({
      command_id: "cleanup-apply",
      confirmed: true,
      plan_digest: MAINTENANCE.maintenance.soft.digest,
    });
  });

  test("the hard cleanup asks for HARD and binds the hard plan", () => {
    const { socket } = renderHarness();
    open(/Обслуживание/);
    act(() => fireEvent.click(within($("#harness-maintenance")).getByRole("button", { name: /^Hard/ })));
    act(() => fireEvent.click(screen.getByRole("button", { name: "Очистить (hard)…" })));
    const dialog = screen.getByRole("dialog");
    const run = within(dialog).getByRole("button", { name: "Запустить" }) as HTMLButtonElement;
    expect(run.disabled).toBe(true);
    act(() => fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "HARD" } }));
    act(() => fireEvent.click(run));
    expect(socket.request("job.start")).toMatchObject({
      command_id: "cleanup-hard-apply",
      confirmed: true,
      confirmation: "HARD",
      plan_digest: MAINTENANCE.maintenance.hard.digest,
    });
  });

  test("a worktree removal asks with the worktree path, and a finished job refreshes the facts", () => {
    const { socket } = renderHarness();
    open(/Обслуживание/);
    act(() => fireEvent.click(screen.getByRole("button", { name: "Удалить… issue-1-done" })));
    act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Запустить" })));
    const start = socket.request("job.start");
    expect(start).toMatchObject({
      command_id: "worktree-remove",
      values: { worktree: MAINTENANCE.maintenance.worktrees[0]!.path },
    });
    const before = socket.sent.filter((body) => body.type === "harness.overview").length;
    act(() =>
      socket.reply(
        jobReply(start.id, "job.start", { command_id: "worktree-remove", phase: "completed", done: true, returncode: 0 }),
      ),
    );
    const overviews = socket.sent.filter((body) => body.type === "harness.overview");
    expect(overviews.length).toBe(before + 1);
    expect(overviews.at(-1)).toMatchObject({ force: true });
    expect(socket.request("harness.maintenance")).toMatchObject({ force: true });
  });

  test("the command catalog: groups, search, a reversible run, a typed confirmation and blocked rows", () => {
    const { socket } = renderHarness();
    open(/Обслуживание/);
    const catalog = $("#harness-commands");
    const chips = [...catalog.querySelectorAll(".ds-hx-chips button")].map((chip) => chip.textContent);
    expect(chips).toEqual(["Все 6", "Очистка 3", "Скиллы 1", "Health 0", "Ledger 0", "Прочие 2"]);
    act(() => fireEvent.click(within(catalog).getByRole("button", { name: "Очистка 3" })));
    expect([...catalog.querySelectorAll("[data-command]")].map((row) => row.getAttribute("data-command"))).toEqual(["cleanup-apply", "cleanup-hard-apply", "worktree-remove"]);
    expect(within(catalog).getByRole("button", { name: "Запустить worktree-remove" }).hasAttribute("disabled")).toBe(true);
    act(() => fireEvent.click(within(catalog).getByRole("button", { name: "Все 6" })));
    expect((within(catalog).getByRole("button", { name: "Запустить verify" }) as HTMLButtonElement).disabled).toBe(true);
    expect(catalog.querySelector('[data-command="verify"] .ds-hx-pill')?.textContent).toBe("недоступно");
    expect(catalog.querySelector('[data-command="diff"] .ds-hx-pill')?.textContent).toBe("обратимо");
    act(() => fireEvent.change(within(catalog).getByRole("searchbox"), { target: { value: "харнесс" } }));
    expect([...catalog.querySelectorAll("[data-command]")].map((row) => row.getAttribute("data-command"))).toEqual(["uninstall-apply"]);
    act(() => fireEvent.click(within(catalog).getByRole("button", { name: "Запустить uninstall-apply" })));
    expect(within(screen.getByRole("dialog")).getByText(/UNINSTALL/)).toBeTruthy();
    act(() => fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Отмена" })));
    act(() => fireEvent.change(within(catalog).getByRole("searchbox"), { target: { value: "" } }));
    act(() => fireEvent.click(within(catalog).getByRole("button", { name: "Запустить diff" })));
    expect(socket.request("job.start")).toMatchObject({ command_id: "diff", values: {} });
  });

  test("Инфраструктура: the store and the runtime probe, adapters with their lock files, a failed engine probe", () => {
    renderHarness({ ...HARNESS_OVERVIEW, integrations: INTEGRATIONS, adapters: ADAPTERS, runtime: { state: "online", revision: 41, reason: "" } });
    open(/Инфраструктура/);
    const runtime = $("#harness-runtime");
    const cells = Object.fromEntries([...runtime.querySelectorAll(".ds-hx-kv-cell")].map((cell) => [cell.querySelector("dt")?.textContent, cell.querySelector("dd")?.textContent]));
    expect(cells).toEqual({
      Authority: "file-ledger",
      "Ledger format": "v3",
      "DB schema": "нет данных",
      Generation: "generation-1",
      "Audit records": "12",
      Cutover: "не выполнен",
      "Runtime revision": "41 · работает",
    });
    const adapters = [...document.querySelectorAll("#harness-adapters [data-adapter]")];
    expect(adapters.map((card) => card.getAttribute("data-adapter"))).toEqual(["Claude Code", "Codex", "Gemini", "Antigravity", "GitHub"]);
    expect(adapters.map((card) => card.querySelector("svg")?.getAttribute("data-icon"))).toEqual(["terminal", "command", "terminal", "runtime", "github-mark"]);
    expect(adapters[1]?.textContent).toContain("CLI не найден");
    expect(adapters[1]?.textContent).toContain("locally changed adapter");
    expect([...document.querySelectorAll("#harness-adapters [data-adapter-file] .ds-hx-pill")].map((pill) => pill.textContent)).toEqual(["Актуально", "Устарело"]);
    const containers = $("#harness-containers");
    expect(containers.querySelector(".ds-panel-title")?.textContent).toContain("daemon не отвечает");
    expect($("#harness-engine-line").textContent).toBe("docker");
    const facts = [...containers.querySelectorAll("[data-fact='images-volumes'] > span")].map((item) => (item as HTMLElement).title);
    expect(facts).toEqual(["docker images: код 1", "docker volume ls: код 1"]);
    expect($("#harness-engine-note").textContent).toContain("Cannot connect to the Docker daemon");
    act(() => fireEvent.click(within(containers).getByRole("button", { name: /План очистки/ })));
    expect(screen.getByRole("tab", { name: /Обслуживание/ }).getAttribute("aria-selected")).toBe("true");
  });

  test("a runtime that does not answer says why; a probed engine shows its inventory", () => {
    renderHarness({
      ...HARNESS_OVERVIEW,
      runtime: { state: "offline", revision: null, reason: "runtime не отвечает (runtime_unavailable)" },
      containers: {
        engine: "podman", version: "5.2.0", cgroup_driver: "systemd", cgroup_version: "v2", selinux: true,
        rootless: true, info_problem: null, images: 3, images_problem: null, volumes: 2, volumes_problem: null,
      },
    });
    open(/Инфраструктура/);
    expect($("#harness-runtime").textContent).toContain("не отвечает");
    expect($("#harness-runtime-reason").textContent).toBe("runtime не отвечает (runtime_unavailable)");
    expect($("#harness-engine-line").textContent).toBe("podman · 5.2.0 · rootless · cgroup v2 · systemd");
    expect($("[data-fact='images-volumes']").textContent).toBe("3 обр. / 2 томов");
    expect($("#harness-engine").textContent).toContain("rootless · SELinux вкл.");
    expect($("#harness-containers .ds-panel-title").textContent).toContain("daemon отвечает");
    expect($("#harness-container-plan").textContent).toBe("очистка контейнеров: 0 в плане soft/hard");
  });

  test("in English the tabs, headings, states and reasons are translated", () => {
    renderHarness(HARNESS_OVERVIEW, "?lang=en");
    expect(screen.getByRole("tab", { name: /Overview and loop/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: /Maintenance and commands/ })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: /Installation and package contents/ })).toBeTruthy();
    expect(document.querySelectorAll("#harness-install .ds-hx-item .ds-hx-pill")[1]?.textContent).toBe("Drift");
    expect(screen.getByText(/worktree has uncommitted changes/)).toBeTruthy();
  });
});

describe("the Harness page model", () => {
  test("groups the catalog commands and words a class without its symbol", () => {
    expect(["cleanup-hard", "worktree-remove", "lock-project-skills", "health-online-fix", "ledger-reset", "repo-map"].map(category)).toEqual([
      "cleanup", "cleanup", "skills", "health", "ledger", "other",
    ]);
    expect(classWord("⊘ удаление")).toBe("удаление");
    expect(classWord("✔ reversible")).toBe("reversible");
  });

  test("a plan path is shown relative to the project of the plan root", () => {
    expect(projectPath("/work/project/.harness/.sandboxes/cache", "/work/project/.harness")).toBe(".harness/.sandboxes/cache");
    expect(projectPath("/elsewhere/file", "/work/project/.harness")).toBe("/elsewhere/file");
  });
});
