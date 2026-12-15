/* Shared route-rendering helper for console web integration tests. */
import { act, render } from "@testing-library/react";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock } from "./fake-socket";

export interface MountedRoute {
  socket: FakeSocket;
  clock: ManualClock;
}

/** Navigate to `hash`, render `<LanguageProvider><App /></LanguageProvider>`, and open its socket. */
export function renderAppRoute(hash: string): MountedRoute {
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

/** Track request ids already answered per socket instance so repeat helper calls stay idempotent. */
export function createAnswerTracker(): (socket: FakeSocket, id: unknown) => boolean {
  const answered = new WeakMap<FakeSocket, Set<unknown>>();
  return (socket: FakeSocket, id: unknown) => {
    const ids = answered.get(socket) ?? new Set<unknown>();
    answered.set(socket, ids);
    if (ids.has(id)) return false;
    ids.add(id);
    return true;
  };
}
