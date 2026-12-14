import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";
import { ConsoleProvider } from "../../harness/console/frontend/src/useConsole";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import type { SocketFactory, SocketLike } from "../../harness/console/frontend/src/ws/client";
import { useScreen } from "../../harness/console/frontend/src/screens/useScreen";

class FakeSocket implements SocketLike {
  static last: FakeSocket;
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(_url: string) {
    FakeSocket.last = this;
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data) as Record<string, unknown>);
  }

  close(): void {
    this.readyState = 3;
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.();
  }

  reply(payload: Record<string, unknown>): void {
    this.onmessage?.({ data: JSON.stringify(payload) });
  }
}

function Probe() {
  const state = useScreen(
    { type: "orchestration.snapshot" },
    (value) => (value && typeof value === "object" ? (value as { role?: string }) : null),
  );
  return <div data-testid="role">{state.data?.role ?? "empty"}</div>;
}

describe("live WebSocket role-transition refresh", () => {
  afterEach(() => {
    // Cleanup handled by vitest/testing-library
  });

  test("useScreen refetches orchestration.snapshot when orchestration.subscribe delivers role transition events", () => {
    const client = createConsoleClient({
      url: "ws://127.0.0.1:8765/ws",
      WebSocket: FakeSocket as unknown as SocketFactory,
      timers: {
        setTimeout: () => 0,
        clearTimeout: () => {},
      },
      probeHealth: async () => true,
    });

    render(
      <ConsoleProvider client={client}>
        <Probe />
      </ConsoleProvider>,
    );

    const socket = FakeSocket.last;
    act(() => {
      socket.open();
    });

    const initialScreenReq = socket.sent.find((m) => m.type === "orchestration.snapshot");
    expect(initialScreenReq).toBeDefined();

    act(() => {
      socket.reply({
        v: 1,
        id: initialScreenReq!.id,
        type: "orchestration.snapshot",
        ok: true,
        cached: false,
        age_seconds: 0,
        snapshot_id: 1,
        text: JSON.stringify({ role: "developer" }),
        next: 20,
        done: true,
      });
    });
    expect(screen.getByTestId("role").textContent).toBe("developer");

    const subReq = socket.sent.find((m) => m.type === "orchestration.subscribe");
    expect(subReq).toBeDefined();

    const screenCountBefore = socket.sent.filter((m) => m.type === "orchestration.snapshot").length;

    act(() => {
      socket.reply({
        v: 1,
        id: subReq!.id,
        type: "orchestration.subscribe",
        ok: true,
        kind: "events",
        cursor: "j-2",
        events: [
          {
            seq: 2,
            event: "dispatch.transition",
            batch_id: "batch-1",
            dispatch_id: "d-2",
            role: "code-review",
            from: null,
            to: "dispatched",
          },
        ],
      });
    });

    const screenReqsAfter = socket.sent.filter((m) => m.type === "orchestration.snapshot");
    expect(screenReqsAfter.length).toBeGreaterThan(screenCountBefore);

    const latestScreenReq = screenReqsAfter.at(-1)!;
    act(() => {
      socket.reply({
        v: 1,
        id: latestScreenReq.id,
        type: "orchestration.snapshot",
        ok: true,
        cached: false,
        age_seconds: 0,
        snapshot_id: 2,
        text: JSON.stringify({ role: "code-review" }),
        next: 22,
        done: true,
      });
    });
    expect(screen.getByTestId("role").textContent).toBe("code-review");
  });
});
