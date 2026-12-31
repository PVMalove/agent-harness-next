/* The site demo's socket stand-in (src/demo/fakeSocket.ts): the real console client over it gets
   the Home snapshot and every screen snapshot, while commands are refused and nothing waits for a
   reply. */
import { afterEach, describe, expect, test, vi } from "vitest";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import type { ClientEvent, JobEvent, ScreenEvent, ScreenRequest } from "../../harness/console/frontend/src/ws/client";
import { DemoSocket, answer } from "../../harness/console/frontend/src/demo/fakeSocket";
import { buildSagaTree, buildStageStrip } from "../../harness/console/frontend/src/ws/logs";
import type { LogEntryPayload, LogsEvent } from "../../harness/console/frontend/src/ws/logs";

function connect() {
  const events: ClientEvent[] = [];
  const screens: ScreenEvent[] = [];
  const jobs: JobEvent[] = [];
  const client = createConsoleClient({
    url: "ws://demo.invalid/ws",
    WebSocket: DemoSocket,
    timers: { setTimeout: (callback, ms) => setTimeout(callback, ms), clearTimeout: (handle) => clearTimeout(handle as number) },
    probeHealth: () => Promise.reject(new Error("the demo never probes the network")),
  });
  client.subscribe((event) => events.push(event));
  client.subscribeScreens((event) => screens.push(event));
  client.subscribeJobs((event) => jobs.push(event));
  client.start();
  return { client, events, screens, jobs };
}

const SCREENS: readonly ScreenRequest[] = [
  { type: "diagnostics.snapshot" },
  { type: "features.snapshot" },
  { type: "harness.overview" },
  { type: "harness.maintenance" },
  { type: "update_harness.snapshot" },
  { type: "update_harness.diff", params: { path: "AGENTS.md" } },
  { type: "open_project.snapshot" },
  { type: "task_board.specs" },
  { type: "task_board.snapshot", params: { spec: "#501" } },
  { type: "orchestration.snapshot" },
  { type: "reports.snapshot" },
  { type: "reports.report", params: { dispatch_id: "d-1" } },
  { type: "reports.brief", params: { dispatch_id: "d-1" } },
  { type: "reports.timeline", params: { batch_id: "b-1" } },
  { type: "recovery.view", params: { batch: "b-1", skip: [] } },
  { type: "container_route.view", params: { batch: "b-1", role: "", runtime: "" } },
  { type: "fmea.snapshot" },
  { type: "configuration.snapshot" },
  { type: "skill_profiles.snapshot" },
  { type: "batch.commits", params: { batch: "b-1" } },
  { type: "context_package.map", params: { batch: "b-1" } },
  { type: "review_benchmark.snapshot" },
  { type: "review_benchmark.compare", params: { baseline: "20261227T101500Z-0a1b2c3d", variant: "20261228T090000Z-4e5f6a7b" } },
  { type: "review_benchmark.findings", params: { run: "20261227T101500Z-0a1b2c3d" } },
  { type: "help.snapshot", params: { language: "en" } },
];

describe("the demo socket", () => {
  afterEach(() => vi.useRealTimers());

  test("connects the console and serves Home and every screen snapshot", async () => {
    const { client, events, screens } = connect();
    await vi.waitFor(() => expect(events.some((event) => event.type === "snapshot")).toBe(true));
    for (const request of SCREENS) expect(client.requestScreen(request), request.type).toBe(true);
    await vi.waitFor(() => expect(screens).toHaveLength(SCREENS.length));
    expect(screens.filter((event) => event.type === "screen-error")).toEqual([]);
    expect(events.some((event) => event.type === "closed" || event.type === "error")).toBe(false);
    client.stop();
  });

  test("refuses every command start with a code the console shows", async () => {
    const { client, events, jobs } = connect();
    await vi.waitFor(() => expect(events.some((event) => event.type === "open")).toBe(true));
    client.requestCommands("harness");
    client.startJob({ command_id: "diff", confirmed: true });
    await vi.waitFor(() => expect(jobs.some((event) => event.type === "job-error")).toBe(true));
    expect(jobs.find((event) => event.type === "job-error")).toMatchObject({ request: "job.start", code: "unavailable_command" });
    expect(jobs.find((event) => event.type === "commands")).toMatchObject({ section: "harness" });
    client.stop();
  });

  test("streams synthetic logs with a finished and a stopped Saga, and pauses them", async () => {
    const { client, events } = connect();
    const logs: LogsEvent[] = [];
    client.subscribeLogs((event) => logs.push(event));
    await vi.waitFor(() => expect(events.some((event) => event.type === "open")).toBe(true));
    client.followLogs();
    await vi.waitFor(() => expect(logs.some((event) => event.type === "entries")).toBe(true));
    expect(logs[0]).toMatchObject({ type: "state", runtimeSource: "available", paused: false });
    const entries = logs.flatMap((event): LogEntryPayload[] => (event.type === "entries" ? event.entries : []));
    expect(new Set(entries.map((entry) => entry.source))).toEqual(new Set(["console", "runtime"]));
    expect(buildSagaTree(entries).map((saga) => saga.status).sort()).toEqual(["error", "ok"]);
    expect(buildStageStrip(entries, { batchId: "b-887" }).known).toBe(true);

    client.pauseLogs();
    await vi.waitFor(() => expect(logs.at(-1)).toEqual({ type: "control", paused: true }));
    client.resumeLogs();
    await vi.waitFor(() => expect(logs.at(-1)).toEqual({ type: "control", paused: false }));
    expect(logs.some((event) => event.type === "logs-error")).toBe(false);
    client.stop();
  });

  test("answers an unknown request with a refusal instead of silence", () => {
    expect(answer({ id: "1-1", type: "advisor.ask" })).toEqual([
      { ok: false, error: { code: "unavailable", message: expect.any(String) } },
    ]);
  });
});
