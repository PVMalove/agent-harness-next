import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { BoardStatePanel } from "../../harness/console/frontend/src/board/BoardViews";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { ProjectsTab } from "../../harness/console/frontend/src/project/ProjectsTab";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import type { OpenProjectFacts } from "../../harness/console/frontend/src/ws/projectScreens";
import homeFixture from "./fixtures/home-snapshot.json";
import { FakeSocket, ManualClock, answerHarness, screenPage, snapshotReply } from "./fake-socket";

const SPIN_WAIT_MS = 1000;

function mountRoute(hash: string) {
  window.location.hash = hash;
  const clock = new ManualClock();
  const client = createConsoleClient({
    url: "ws://127.0.0.1:1/ws",
    WebSocket: FakeSocket,
    timers: clock,
    probeHealth: async () => false,
  });
  render(
    <LanguageProvider>
      <App client={client} />
    </LanguageProvider>,
  );
  const socket = FakeSocket.last;
  act(() => socket.open());
  return { socket, clock };
}

function errorReply(id: unknown, type: string): Record<string, unknown> {
  return { v: 1, id, type, ok: false, error: { code: "unavailable", message: "test error" } };
}

const byId = (id: string) => document.getElementById(id) as HTMLButtonElement;

describe("RefreshButton loading states", () => {
  beforeEach(() => {
    FakeSocket.reset();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  test("Home refresh button keeps spinning past 650ms until home.snapshot answers", () => {
    const { socket } = mountRoute("#/");
    const firstHome = socket.request("home.snapshot");
    act(() => socket.reply(snapshotReply(firstHome.id, homeFixture)));

    const btn = byId("home-refresh");
    expect(btn.getAttribute("data-spinning")).toBeNull();

    act(() => fireEvent.click(btn));
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    const nextHome = socket.request("home.snapshot");
    act(() => socket.reply(snapshotReply(nextHome.id, homeFixture)));
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });

  test.each([
    ["#harness-refresh", "#/harness", "harness.overview"],
    ["#orch-refresh", "#/orchestration", "orchestration.snapshot"],
    ["#diag-refresh", "#/diagnostics", "diagnostics.snapshot"],
    ["#update-recheck", "#/update-harness", "update_harness.snapshot"],
    ["#reports-refresh", "#/reports", "reports.snapshot"],
    ["#configuration-refresh", "#/configuration", "configuration.snapshot"],
    ["#work-refresh", "#/agent-activity", "orchestration.snapshot"],
    ["#board-refresh", "#/board", "task_board.specs"],
  ] as const)("%s keeps spinning past 650ms until %s replies", (selector, hash, reqType) => {
    const { socket } = mountRoute(hash);
    const btn = document.querySelector(selector) as HTMLButtonElement;
    expect(btn).toBeTruthy();

    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    for (const req of socket.sent.filter((body) => body.type === reqType)) {
      act(() => socket.reply(errorReply(req.id, reqType)));
    }
    if (hash === "#/harness") {
      for (const req of socket.sent.filter((body) => body.type === "harness.maintenance")) {
        act(() => socket.reply(errorReply(req.id, "harness.maintenance")));
      }
    }
    if (hash === "#/diagnostics") {
      for (const req of socket.sent.filter((body) => body.type === "features.snapshot")) {
        act(() => socket.reply(errorReply(req.id, "features.snapshot")));
      }
    }
    if (hash === "#/agent-activity") {
      for (const req of socket.sent.filter((body) => body.type === "steps.subscribe")) {
        act(() => socket.reply(errorReply(req.id, "steps.subscribe")));
      }
    }
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });

  test("Harness refresh button stays spinning if maintenance is still in flight after overview answers", () => {
    const { socket } = mountRoute("#/harness");
    const btn = byId("harness-refresh");
    act(() => answerHarness(socket));
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBeNull();

    act(() => fireEvent.click(btn));
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    const ov = socket.request("harness.overview");
    act(() => socket.reply(errorReply(ov.id, "harness.overview")));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    const mt = socket.request("harness.maintenance");
    act(() => socket.reply(screenPage(mt.id, "harness.maintenance", JSON.stringify({ maintenance: null, error: "err" }))));
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });

  test("Repo Map refresh button keeps spinning past 650ms until repo_map.snapshot replies", () => {
    const { socket } = mountRoute("#/repo-map");
    const btn = byId("repo-refresh");
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    const req = socket.request("repo_map.snapshot");
    act(() => socket.reply(errorReply(req.id, "repo_map.snapshot")));
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });

  test("BoardStatePanel forwards loading prop to its RefreshButton", () => {
    const { container, rerender } = render(
      <LanguageProvider>
        <BoardStatePanel kind="nospecs" onRefresh={() => {}} loading={true} />
      </LanguageProvider>,
    );
    const btn = container.querySelector("button[data-spinning]") as HTMLButtonElement;
    expect(btn.getAttribute("data-spinning")).toBe("true");
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBe("true");

    rerender(
      <LanguageProvider>
        <BoardStatePanel kind="nospecs" onRefresh={() => {}} loading={false} />
      </LanguageProvider>,
    );
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });

  test("ProjectsTab local path check button stops after the 650ms click pulse", () => {
    const facts: OpenProjectFacts = {
      repo: "/work/project",
      target: null,
      error: "",
      blockers: {},
      candidates: [],
      contents: {},
    };
    const { container } = render(
      <LanguageProvider>
        <ProjectsTab facts={facts} home={null} copied="" onCopy={async () => true} onInstall={() => {}} />
      </LanguageProvider>,
    );
    const btn = container.querySelector("#open-project-path button") as HTMLButtonElement;
    act(() => fireEvent.click(btn));
    expect(btn.getAttribute("data-spinning")).toBe("true");
    act(() => vi.advanceTimersByTime(SPIN_WAIT_MS));
    expect(btn.getAttribute("data-spinning")).toBeNull();
  });
});
