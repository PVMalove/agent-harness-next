/* Client state of Repo Map only: the server owns builds, output and the mutation slot. The general
   map comes from repo_map.snapshot; a task map from context_package.map of the chosen batch; the
   batches from the ledger of reports.snapshot. A build runs through the CommandPanel of the job
   section `repo-map`; its finished job is handed back here, and its stdout (a map that a degraded
   build does not cache) is shown for the HEAD it was built for. */
import { useCallback, useEffect, useState } from "react";
import { useScreen } from "../screens/useScreen";
import type { ScreenError } from "../screens/useScreen";
import { useConsole } from "../useConsole";
import { screenKey } from "../ws/client";
import type { ScreenRequest } from "../ws/client";
import { parseContextMap } from "../ws/contextMap";
import type { ContextMap } from "../ws/contextMap";
import type { LocalJob } from "../ws/jobs";
import { parseReports } from "../ws/ledger";
import { parseRepoMap } from "../ws/repoMap";
import type { RepoMap, RepoMapFacts } from "../ws/repoMap";

export function useRepoMap() {
  const { client, state } = useConsole();
  const [facts, setFacts] = useState<RepoMapFacts | null>(null);
  const [ageSeconds, setAgeSeconds] = useState<number | null>(null);
  const [built, setBuilt] = useState<RepoMap | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [buildError, setBuildError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const stopMap = client.subscribeRepoMap((event) => {
      setLoading(false);
      if (event.type === "facts") { setFacts(event.facts); setAgeSeconds(event.ageSeconds); setError(null); }
      else setError(event.code);
    });
    const stopOpen = client.subscribe((event) => {
      if (event.type === "open") { setLoading(true); client.requestRepoMap(); }
    });
    setLoading(true);
    client.requestRepoMap();
    return () => { stopMap(); stopOpen(); };
  }, [client]);
  const refresh = useCallback(() => {
    setLoading(true);
    client.requestRepoMap(true);
  }, [client]);
  /** The build job finished: its stdout is the map when it completed cleanly. */
  const onBuilt = useCallback((job: LocalJob) => {
    if (job.command_id !== "repo-map-build") return;
    setBuildError(null);
    if (job.phase === "completed" && job.returncode === 0 && !job.truncated) {
      let map: RepoMap | null = null;
      try { map = parseRepoMap(JSON.parse(job.output.filter((f) => f.channel === "stdout").map((f) => f.text).join(""))); }
      catch { /* An invalid result cannot replace the last valid map. */ }
      if (map) setBuilt(map);
      else setBuildError("invalid_build");
    } else if (job.truncated) setBuildError("truncated");
    else if (job.phase === "failed" || (job.returncode !== null && job.returncode !== 0)) setBuildError("build_failed");
    setLoading(true);
    client.requestRepoMap(true);
  }, [client]);
  const map = facts?.map ?? (built?.commit === facts?.head ? built : null);
  return { client, state, facts, ageSeconds, map, loading, error: error ?? buildError, refresh, onBuilt };
}

/** The batches of the ledger, newest first, for the task picker. */
export function useBatches() {
  const screen = useScreen({ type: "reports.snapshot" }, parseReports);
  const batches = screen.data ? [...screen.data.batches].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0)) : null;
  return { batches, error: screen.error };
}

export interface TaskMapState { data: ContextMap | null; error: ScreenError | null; loading: boolean; refresh: () => void }

/** The repo map of the newest Context Package of `batch`; nothing is asked without a batch.
    Asked again after a reconnect; the reply of another batch is never shown. */
export function useContextMap(batch: string | null): TaskMapState {
  const { client } = useConsole();
  const request: ScreenRequest | null = batch ? { type: "context_package.map", params: { batch } } : null;
  const key = request ? screenKey(request) : null;
  const [found, setFound] = useState<Omit<TaskMapState, "refresh"> & { key: string | null }>({ key: null, data: null, error: null, loading: false });
  useEffect(() => {
    if (!key || !batch) return;
    setFound({ key, data: null, error: null, loading: true });
    const ask = () => client.requestScreen({ type: "context_package.map", params: { batch } });
    const stopScreens = client.subscribeScreens((event) => {
      if (event.key !== key) return;
      if (event.type === "screen-error") { setFound({ key, data: null, error: { code: event.code, message: event.message }, loading: false }); return; }
      const parsed = parseContextMap(event.value);
      setFound({ key, data: parsed, error: parsed ? null : { code: "invalid", message: "" }, loading: false });
    });
    const stopOpen = client.subscribe((event) => { if (event.type === "open") ask(); });
    ask();
    return () => { stopScreens(); stopOpen(); };
  }, [client, key, batch]);
  const refresh = useCallback(() => {
    if (!key || !batch) return;
    setFound((prev) => ({ ...prev, key, loading: true }));
    client.requestScreen({ type: "context_package.map", params: { batch } });
  }, [client, key, batch]);
  return found.key === key && key !== null ? { ...found, refresh } : { data: null, error: null, loading: key !== null, refresh };
}
