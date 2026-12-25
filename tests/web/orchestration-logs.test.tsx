import { act, fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { LogEntryPayload } from "../../harness/console/frontend/src/ws/logs";
import { FakeSocket, ROSTER, rosterReply, stepsReply } from "./fake-socket";
import ORCHESTRATION from "./fixtures/orch-snapshot.json";
import { renderAppRoute } from "./render-route";

function answerPaged(socket: FakeSocket, type: string, value: unknown) {
  const req = socket.request(type);
  const text = JSON.stringify(value);
  socket.reply({ v: 1, id: req.id, type, ok: true, snapshot_id: 1, text, next: text.length, done: true, cached: false, age_seconds: 1 });
}

function makeLog(overrides: Partial<LogEntryPayload> = {}): LogEntryPayload {
  return {
    seq: 1,
    timestamp: "2026-12-25T10:15:30.000Z",
    level: "Information",
    source_context: "runtime.saga",
    message: "stage message",
    source: "runtime",
    correlation_id: "corr-100",
    saga_id: "saga-1",
    step_id: null,
    epic_id: "epic-9",
    batch_id: "b-887",
    dispatch_id: "d-wip",
    ticket: "#887",
    properties: {},
    ...overrides,
  };
}

function renderLogs(query = "?tab=logs") {
  const { socket } = renderAppRoute(`#/orchestration${query}`);
  act(() => answerPaged(socket, "orchestration.snapshot", ORCHESTRATION));
  return socket;
}

function sendLogs(socket: FakeSocket, entries: LogEntryPayload[], dropped = 0) {
  const req = socket.request("logs.subscribe");
  act(() => {
    socket.reply({
      v: 1,
      id: req.id,
      type: "logs.subscribe",
      ok: true,
      kind: "state",
      cursor: entries.length,
      paused: false,
      runtime_source: "available",
      runtime_reason: null,
    });
    socket.reply({
      v: 1,
      id: req.id,
      type: "logs.subscribe",
      ok: true,
      kind: "entries",
      cursor: entries.length,
      dropped,
      entries,
    });
  });
  return req;
}

beforeEach(() => {
  FakeSocket.reset();
});

describe("Orchestration Logs tab", () => {
  test("explicitly shows Known=false when the selected batch/Saga has no stage events", () => {
    const socket = renderLogs("?tab=logs&batch=b-887");
    sendLogs(socket, [makeLog({ seq: 1, step_id: null, properties: {} })]);

    const strip = document.querySelector("#orch-logs-stage-strip") as HTMLElement;
    expect(strip.getAttribute("data-known")).toBe("false");
    expect(strip.textContent).toContain("Known=false");
  });

  test("renders live entries, pause/resume, filters, JSON/exception drawer, stage strip and Saga tree", () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    const socket = renderLogs("?tab=logs&batch=b-887");
    const subReq = sendLogs(
      socket,
      [
        makeLog({
          seq: 1,
          level: "Information",
          step_id: "architect",
          correlation_id: "corr-a",
          message: "ok step",
          properties: { role: "architect", status: "completed" },
        }),
        makeLog({
          seq: 2,
          level: "Error",
          step_id: "verify",
          correlation_id: "corr-b",
          message: "\x1b[31mboom\x1b[0m failure",
          properties: { role: "developer", attempt: 2, exception: "RuntimeError: exploded" },
        }),
        makeLog({
          seq: 3,
          level: "Warning",
          batch_id: "b-888",
          saga_id: "saga-2",
          correlation_id: "corr-c",
          message: "other batch warning",
          properties: {},
        }),
      ],
      1,
    );

    // Synced to batch b-887 initially: entry #3 is filtered out.
    expect(document.querySelectorAll("#orch-logs-list .ds-orch-log-row")).toHaveLength(2);
    expect(document.querySelector("#orch-logs-status")?.textContent).toContain("пропущено: 1");

    // Stage strip is known=true because step_id entries exist.
    const strip = document.querySelector("#orch-logs-stage-strip") as HTMLElement;
    expect(strip.getAttribute("data-known")).toBe("true");
    expect(strip.textContent).toContain("architect");
    expect(strip.textContent).toContain("verify");

    // Saga tree contains saga-1.
    expect(document.querySelector('#orch-logs-saga-tree [data-saga="saga-1"]')).not.toBeNull();

    // Pause / resume.
    act(() => fireEvent.click(document.querySelector("#orch-logs-pause") as HTMLElement));
    const pauseReq = socket.request("logs.pause");
    expect(pauseReq.request_id).toBe(subReq.id);
    act(() => socket.reply({ v: 1, id: pauseReq.id, type: "logs.pause", ok: true, paused: true }));
    expect(document.querySelector("#orch-logs-status")?.getAttribute("data-paused")).toBe("true");

    // Copy plain line strips ANSI.
    const errRow = document.querySelector('#orch-logs-list [data-seq="2"]') as HTMLElement;
    act(() => fireEvent.click(within(errRow).getByRole("button", { name: "Копировать строку" })));
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(String(writeText.mock.calls[0]?.[0])).not.toContain("\x1b");
    expect(String(writeText.mock.calls[0]?.[0])).toContain("boom failure");

    // Expand JSON properties + exception block.
    act(() => fireEvent.click(within(errRow).getByRole("button", { name: "JSON" })));
    expect(errRow.textContent).toContain('"attempt": 2');
    expect(errRow.textContent).toContain("RuntimeError: exploded");

    // Click correlation_id navigates/filters to matching entries.
    act(() => fireEvent.click(errRow.querySelector('[data-correlation-id="corr-b"]') as HTMLElement));
    expect(document.querySelectorAll("#orch-logs-list .ds-orch-log-row")).toHaveLength(1);
    expect(document.querySelector("#orch-logs-list .ds-orch-log-row")?.getAttribute("data-seq")).toBe("2");

    // Clear filters shows all batches (including b-888).
    act(() => fireEvent.click(document.querySelector("#orch-logs-clear-filters") as HTMLElement));
    expect(document.querySelectorAll("#orch-logs-list .ds-orch-log-row")).toHaveLength(3);
  });

  test("Pipeline batch card opens the Logs tab synced to that batch", () => {
    const { socket } = renderAppRoute("#/orchestration");
    act(() => answerPaged(socket, "orchestration.snapshot", ORCHESTRATION));

    const card = document.querySelector('#orch-batch-cards [data-batch="b-888"]') as HTMLElement;
    act(() => fireEvent.click(within(card).getByRole("button", { name: "Логи" })));
    expect(document.querySelector("#orch-logs-panel")).not.toBeNull();
    expect((document.querySelector("#orch-logs-batch") as HTMLSelectElement).value).toBe("b-888");
  });

  test("AgentActivity links to Orchestration Logs with batch, dispatch_id and correlation_id", () => {
    const { socket } = renderAppRoute("#/agent-activity?batch=batch-885");
    act(() => answerPaged(socket, "orchestration.snapshot", ORCHESTRATION));
    const stepsReq = socket.request("steps.subscribe");
    act(() => {
      socket.reply(rosterReply(stepsReq.id, true, ROSTER));
      socket.reply(
        stepsReply(stepsReq.id, [
          {
            origin: "agent",
            dispatch_id: "dispatch-dev",
            batch_id: "batch-885",
            role: "developer",
            source: "structured",
            structure: "available",
            kind: "tool",
            text: "calling runtime corr=corr-77",
            observed_at: "2026-12-25T10:15:30Z",
          },
        ]),
      );
    });
    const link = screen.getByRole("link", { name: "Логи" }) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(
      "#/orchestration?tab=logs&batch=batch-885&dispatch_id=dispatch-dev&correlation_id=corr-77",
    );
  });
});
