import { beforeEach, describe, expect, test } from "vitest";
import {
  DEFAULT_LOG_BACKLOG,
  EMPTY_LOGS,
  EMPTY_LOG_FILTER,
  LOG_LEVELS,
  LOG_LEVEL_META,
  MAX_LOG_ENTRIES,
  buildSagaTree,
  buildStageStrip,
  extractException,
  filterLogs,
  parseLogsReply,
  plainLogLine,
  reduceLogs,
  stripAnsi,
} from "../../harness/console/frontend/src/ws/logs";
import type { LogEntryPayload, LogsEvent } from "../../harness/console/frontend/src/ws/logs";
import { FakeSocket, openConsoleClient } from "./fake-socket";

function makeEntry(overrides: Partial<LogEntryPayload> = {}): LogEntryPayload {
  return {
    seq: 1,
    timestamp: "2026-12-25T10:15:30.000Z",
    level: "Information",
    source_context: "runtime.saga",
    message: "step finished",
    source: "runtime",
    correlation_id: "corr-1",
    saga_id: "saga-1",
    step_id: "plan",
    epic_id: "epic-100",
    batch_id: "batch-1",
    dispatch_id: "dispatch-1",
    ticket: "#1594",
    properties: {},
    ...overrides,
  };
}

const logRequests = (socket: FakeSocket) => socket.sent.filter((body) => body.type === "logs.subscribe");

function setup() {
  const events: LogsEvent[] = [];
  const { clock, client } = openConsoleClient((c) => c.subscribeLogs((event) => events.push(event)));
  return { clock, events, client };
}

beforeEach(() => FakeSocket.reset());

describe("logs.subscribe protocol on ConsoleClient", () => {
  test("opens lazily, keeps a single subscription, sends pause/resume by request_id and resumes with cursor", () => {
    const { clock, events, client } = setup();
    const first = FakeSocket.last;
    expect(logRequests(first)).toEqual([]);

    expect(client.followLogs()).toBe(true);
    expect(client.followLogs()).toBe(true);
    expect(logRequests(first)).toHaveLength(1);
    const subReq = first.request("logs.subscribe");
    expect(subReq).toEqual({
      id: subReq.id,
      type: "logs.subscribe",
      backlog: DEFAULT_LOG_BACKLOG,
    });

    first.reply({
      v: 1,
      id: subReq.id,
      type: "logs.subscribe",
      ok: true,
      kind: "state",
      cursor: 10,
      paused: false,
      runtime_source: "available",
      runtime_reason: null,
    });
    first.reply({
      v: 1,
      id: subReq.id,
      type: "logs.subscribe",
      ok: true,
      kind: "entries",
      cursor: 12,
      dropped: 0,
      entries: [makeEntry({ seq: 11 }), makeEntry({ seq: 12 })],
    });
    expect(events.map((event) => event.type)).toEqual(["state", "entries"]);

    expect(client.pauseLogs()).toBe(true);
    const pauseReq = first.request("logs.pause");
    expect(pauseReq.request_id).toBe(subReq.id);
    first.reply({ v: 1, id: pauseReq.id, type: "logs.pause", ok: true, paused: true });
    expect(events.at(-1)).toEqual({ type: "control", paused: true });

    first.close();
    clock.advance(10000);
    const second = FakeSocket.last;
    expect(second).not.toBe(first);
    second.open();
    const resub = second.request("logs.subscribe");
    expect(resub.cursor).toBe(12);
    expect(resub.backlog).toBe(DEFAULT_LOG_BACKLOG);
    expect(second.request("logs.pause").request_id).toBe(resub.id);
  });

  test("frees the slot when the server rejects logs.subscribe", () => {
    const { events, client } = setup();
    client.followLogs();
    const socket = FakeSocket.last;
    const id = socket.request("logs.subscribe").id;
    socket.reply({ v: 1, id, type: "logs.subscribe", ok: false, error: { code: "busy", message: "Busy" } });
    expect(events).toEqual([{ type: "logs-error", code: "busy", message: "Busy" }]);
    client.followLogs();
    expect(logRequests(socket)).toHaveLength(2);
  });
});

describe("logs reducer, filters, ANSI stripping and projections", () => {
  test("deduplicates entries by seq and caps the buffer at MAX_LOG_ENTRIES", () => {
    const batch = Array.from({ length: MAX_LOG_ENTRIES + 5 }, (_, index) => makeEntry({ seq: index + 1 }));
    let state = reduceLogs(EMPTY_LOGS, { type: "entries", cursor: batch.length, dropped: 2, entries: batch });
    expect(state.entries).toHaveLength(MAX_LOG_ENTRIES);
    expect(state.entries[0]?.seq).toBe(6);
    expect(state.dropped).toBe(2);

    state = reduceLogs(state, {
      type: "entries",
      cursor: batch.length + 1,
      dropped: 0,
      entries: [makeEntry({ seq: batch.length }), makeEntry({ seq: batch.length + 1 })],
    });
    expect(state.entries).toHaveLength(MAX_LOG_ENTRIES);
    expect(state.entries.at(-1)?.seq).toBe(batch.length + 1);
  });

  test("defines unique glyphs for all 6 levels and strips ANSI from copy text", () => {
    const glyphs = LOG_LEVELS.map((level) => LOG_LEVEL_META[level].glyph);
    expect(new Set(glyphs).size).toBe(6);
    const entry = makeEntry({
      level: "Error",
      message: "\x1b[31mboom\x1b[0m",
      properties: { role: "developer", exception: "Err: \x1b[33mbad\x1b[0m" },
    });
    const plain = plainLogLine(entry);
    expect(plain).toBe(stripAnsi(plain));
    expect(plain).toContain("✖ ERR");
    expect(plain).toContain("developer");
    expect(plain).toContain("boom");
    expect(plain).toContain("corr=corr-1");
    expect(extractException(entry)).toBe("Err: bad");
  });

  test("filters by every ADR 0056 field and full-text search", () => {
    const entries = [
      makeEntry({ seq: 1, level: "Debug", source: "console", source_context: "console.http", saga_id: "s1", epic_id: "e1", batch_id: "b1", dispatch_id: "d1", ticket: "#1", correlation_id: "c1", message: "alpha", properties: { detail: "needle" } }),
      makeEntry({ seq: 2, level: "Warning", source: "runtime", source_context: "runtime.saga", saga_id: "s2", epic_id: "e2", batch_id: "b2", dispatch_id: "d2", ticket: "#2", correlation_id: "c2", message: "beta", properties: {} }),
    ];
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, level: "Warning" }).map((e) => e.seq)).toEqual([2]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, source: "console" }).map((e) => e.seq)).toEqual([1]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, sourceContext: "saga" }).map((e) => e.seq)).toEqual([2]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, sagaId: "s1" }).map((e) => e.seq)).toEqual([1]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, epicId: "e2" }).map((e) => e.seq)).toEqual([2]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, batchId: "b1" }).map((e) => e.seq)).toEqual([1]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, dispatchId: "d2" }).map((e) => e.seq)).toEqual([2]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, ticket: "#1" }).map((e) => e.seq)).toEqual([1]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, correlationId: "c2" }).map((e) => e.seq)).toEqual([2]);
    expect(filterLogs(entries, { ...EMPTY_LOG_FILTER, search: "NEEDLE" }).map((e) => e.seq)).toEqual([1]);
  });

  test("buildStageStrip returns known=false without stage events and groups stage events when present", () => {
    expect(buildStageStrip([], { batchId: "batch-1" })).toEqual({
      known: false,
      stages: [],
      reason: "no_stage_events",
    });
    const noStage = [makeEntry({ step_id: null, batch_id: "batch-1", properties: {} })];
    expect(buildStageStrip(noStage, { batchId: "batch-1" }).known).toBe(false);

    const withStages = [
      makeEntry({ seq: 1, batch_id: "batch-1", saga_id: "saga-1", step_id: "architect", properties: { status: "completed" } }),
      makeEntry({ seq: 2, batch_id: "batch-1", saga_id: "saga-1", step_id: "qa", level: "Error", properties: {} }),
    ];
    const strip = buildStageStrip(withStages, { batchId: "batch-1", sagaId: "saga-1" });
    expect(strip.known).toBe(true);
    expect(strip.stages.map((s) => [s.stage, s.status, s.count])).toEqual([
      ["architect", "ok", 1],
      ["qa", "error", 1],
    ]);
    const tree = buildSagaTree(withStages, { batchId: "batch-1" });
    expect(tree).toHaveLength(1);
    expect(tree[0]).toMatchObject({ sagaId: "saga-1", status: "error", count: 2, steps: ["architect", "qa"] });
  });

  test("parseLogsReply rejects malformed entries", () => {
    expect(parseLogsReply({ kind: "entries", cursor: 1, dropped: 0, entries: [{ level: "NOPE" }] })).toBeNull();
  });
});
