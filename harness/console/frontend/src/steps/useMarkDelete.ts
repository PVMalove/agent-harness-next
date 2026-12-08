/* Marking for deletion from the sessions panel (#1355): a trash icon asks for the confirmation,
   which runs the catalog command `batch-mark-delete` as the server's mutating job with the
   operator's approval and follows it to its result. The coordinator checks the batch state
   again; a refusal is shown as is. After the job ends the ledger is asked again with force, and
   the roster drops the marked dispatches by itself. */
import { useCallback, useEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { useConsole } from "../useConsole";
import type { DeleteTarget } from "./ActivityViews";

export const MARK_DELETE_COMMAND = "batch-mark-delete";

export interface MarkDeleteNotice {
  kind: "ok" | "err";
  text: string;
}

export interface MarkDelete {
  /** The target waiting for its confirmation. */
  pending: DeleteTarget | null;
  running: boolean;
  notice: MarkDeleteNotice | null;
  request(target: DeleteTarget): void;
  confirm(approvedBy: string, reason: string): void;
  cancel(): void;
}

/** The approval time the coordinator records: UTC, to the second. */
export const utcSeconds = (now: Date = new Date()): string => `${now.toISOString().slice(0, 19)}Z`;

export function useMarkDelete(reload: () => void): MarkDelete {
  const { client } = useConsole();
  const { t } = useI18n();
  const [pending, setPending] = useState<DeleteTarget | null>(null);
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState<MarkDeleteNotice | null>(null);
  // The target under way and its job id; "start" until the start reply names the job.
  const active = useRef<{ target: DeleteTarget; job: string } | null>(null);
  const words = useRef({ t, reload });
  words.current = { t, reload };

  const fail = useCallback((target: DeleteTarget, detail: string) => {
    setNotice({
      kind: "err",
      text: words.current.t("{target}: пометка на удаление отклонена — {detail}", { target: target.value, detail }),
    });
  }, []);

  useEffect(
    () =>
      client.subscribeJobs((event) => {
        const current = active.current;
        if (!current) return;
        if (event.type === "job-error" && event.request === "job.start" && current.job === "start") {
          active.current = null;
          setRunning(false);
          fail(current.target, event.message || event.code);
          return;
        }
        if (event.type !== "job" || event.job.command_id !== MARK_DELETE_COMMAND) return;
        if (current.job === "start") current.job = event.job.id;
        if (event.job.id !== current.job || !event.job.done) return;
        active.current = null;
        setRunning(false);
        if (event.job.phase === "completed" && event.job.returncode === 0) {
          setNotice({ kind: "ok", text: words.current.t("{target}: помечено на удаление", { target: current.target.value }) });
        } else {
          const tail = event.job.output.map((fragment) => fragment.text).join("").trim().split("\n").at(-1) ?? "";
          fail(current.target, tail || event.job.phase);
        }
        words.current.reload();
      }),
    [client, fail],
  );

  const request = useCallback((target: DeleteTarget) => {
    if (!target.enabled || active.current) return;
    setNotice(null);
    setPending(target);
  }, []);

  const confirm = useCallback(
    (approvedBy: string, reason: string) => {
      if (!pending || !approvedBy.trim() || !reason.trim()) return;
      setPending(null);
      active.current = { target: pending, job: "start" };
      setRunning(true);
      const sent = client.startJob({
        command_id: MARK_DELETE_COMMAND,
        values: {
          [pending.selector]: pending.value,
          approved_by: approvedBy.trim(),
          approved_at: utcSeconds(),
          reason: reason.trim(),
        },
        confirmed: true,
      });
      if (!sent) {
        active.current = null;
        setRunning(false);
        fail(pending, words.current.t("нет соединения"));
      }
    },
    [client, fail, pending],
  );

  const cancel = useCallback(() => setPending(null), []);

  return { pending, running, notice, request, confirm, cancel };
}
