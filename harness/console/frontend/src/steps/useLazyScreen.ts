/* A screen read of the session island that starts only once `enabled` turns true. The server keeps
   at most eight unfinished requests per connection and answers a ninth `busy`, which the shell then
   shows for the whole page; so the session island reads its commits, its Repo Map and its batch
   chronology one after another instead of in one burst, also when the page asks to read again. Otherwise it behaves as useScreen: asked
   again after a reconnect, the last good value kept while a refresh runs. */
import { useCallback, useEffect, useRef, useState } from "react";
import type { Screen, ScreenError } from "../screens/useScreen";
import { useConsole } from "../useConsole";
import { screenKey } from "../ws/client";
import type { ScreenRequest } from "../ws/client";

export function useLazyScreen<T>(
  request: ScreenRequest,
  parse: (value: unknown) => T | null,
  enabled: boolean,
  /** A new value reads again, keeping the last good value until the reply; a chain re-runs in order. */
  round = 0,
): Screen<T> & { settled: boolean } {
  const { client } = useConsole();
  const key = screenKey(request);
  const latest = useRef(request);
  latest.current = request;
  const [found, setFound] = useState<{ key: string; round: number; data: T | null; error: ScreenError | null; settled: boolean }>({
    key,
    round,
    data: null,
    error: null,
    settled: false,
  });
  const [loading, setLoading] = useState(false);

  const ask = useCallback(() => {
    setLoading(true);
    client.requestScreen({ ...latest.current });
  }, [client, key]);

  useEffect(() => {
    setFound((current) => ({ key, round, data: current.key === key ? current.data : null, error: null, settled: false }));
    if (!enabled) return;
    const stopScreens = client.subscribeScreens((event) => {
      if (event.key !== key) return;
      setLoading(false);
      if (event.type === "screen-error") {
        setFound((current) => ({ key, round, data: current.key === key ? current.data : null, error: { code: event.code, message: event.message }, settled: true }));
        return;
      }
      const parsed = parse(event.value);
      setFound({ key, round, data: parsed, error: parsed === null ? { code: "invalid", message: "" } : null, settled: true });
    });
    const stopOpen = client.subscribe((event) => {
      if (event.type === "open") ask();
    });
    ask();
    return () => {
      stopScreens();
      stopOpen();
    };
    // `parse` is a module function; the key names the request.
  }, [client, key, ask, enabled, round]);

  const refresh = useCallback(() => {
    if (enabled) ask();
  }, [ask, enabled]);
  const current = found.key === key ? found : { round, data: null, error: null, settled: false };
  // Settled only for this round while enabled: in the render that starts a new round, or that
  // disables this read, the next read of the chain already waits.
  const settled = enabled && current.round === round && current.settled;
  return { data: current.data, cached: false, ageSeconds: null, error: current.error, loading, settled, refresh };
}
