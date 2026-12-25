/* The live structured log feed of the console client. One store per client follows the stream
   for the client's lifetime after the Logs tab opens once, so switching tabs keeps the buffer. */
import { useCallback, useEffect, useSyncExternalStore } from "react";
import { useConsole } from "../useConsole";
import type { ConsoleClient } from "../ws/client";
import { EMPTY_LOGS, reduceLogs } from "../ws/logs";
import type { LogsState } from "../ws/logs";

export interface LiveLogs extends LogsState {
  error: string | null;
  pause(): boolean;
  resume(): boolean;
}

interface Store {
  get(): Omit<LiveLogs, "pause" | "resume">;
  subscribe(listener: () => void): () => void;
}

const stores = new WeakMap<ConsoleClient, Store>();

function storeOf(client: ConsoleClient): Store {
  const known = stores.get(client);
  if (known) return known;
  let value: Omit<LiveLogs, "pause" | "resume"> = { ...EMPTY_LOGS, error: null };
  const listeners = new Set<() => void>();
  client.subscribeLogs((event) => {
    value =
      event.type === "logs-error"
        ? { ...value, error: event.code }
        : { ...reduceLogs(value, event), error: null };
    for (const listener of [...listeners]) listener();
  });
  const store: Store = {
    get: () => value,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  stores.set(client, store);
  return store;
}

export function useLiveLogs(): LiveLogs {
  const { client } = useConsole();
  const store = storeOf(client);
  useEffect(() => {
    client.followLogs();
  }, [client]);
  const snapshot = useSyncExternalStore(store.subscribe, store.get);
  const pause = useCallback(() => client.pauseLogs(), [client]);
  const resume = useCallback(() => client.resumeLogs(), [client]);
  return { ...snapshot, pause, resume };
}
