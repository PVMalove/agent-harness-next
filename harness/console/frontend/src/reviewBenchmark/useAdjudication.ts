/* The decision of a human on one Review benchmark finding, as the catalog's reversible job
   `review-benchmark-adjudicate` (kernel/catalog.py), followed to the JSON line it prints. The command
   decides whether the file still is the one the human saw; after any answer the runs and the
   findings are read again, so a refused decision is made anew on the current file. */
import { useCallback, useEffect, useRef, useState } from "react";
import { busyJob } from "../board/statusChange";
import { useI18n } from "../i18n";
import type { I18n } from "../i18n";
import { useConsole } from "../useConsole";
import type { OutputFragment } from "../ws/jobs";
import type { Verdict } from "../ws/reviewBenchmark";

export const ADJUDICATE_COMMAND = "review-benchmark-adjudicate";
/** With both at their limit the request stays below the server's 4096 bytes. */
export const MAX_AUTHOR = 64;
export const MAX_RATIONALE = 1000;

export interface DecisionInput {
  run: string;
  finding: string;
  verdict: Verdict;
  by: string;
  rationale: string;
  /** `adjudications_sha256` of the findings the decision was made on. */
  expected: string;
}

export interface DecisionNotice {
  kind: "ok" | "err";
  reason: string;
  text: string;
}

export interface Adjudication {
  running: boolean;
  notice: DecisionNotice | null;
  submit(decision: DecisionInput): void;
}

interface Outcome {
  finding_id: string;
  result: "changed" | "refused" | "write_error";
  reason: string | null;
  message: string;
}

/** The outcome of the command: the last stdout line that parses as its JSON; null without one. */
export function parseOutcome(output: readonly OutputFragment[]): Outcome | null {
  const lines = output
    .filter((fragment) => fragment.channel === "stdout")
    .map((fragment) => fragment.text)
    .join("")
    .split("\n")
    .filter((line) => line.trim());
  for (const line of lines.reverse()) {
    let value: unknown;
    try {
      value = JSON.parse(line);
    } catch {
      continue;
    }
    if (value === null || typeof value !== "object") continue;
    const { finding_id, result, reason, message } = value as Record<string, unknown>;
    if (
      typeof finding_id === "string" &&
      ["changed", "refused", "write_error"].includes(String(result)) &&
      (reason === null || typeof reason === "string") &&
      typeof message === "string"
    )
      return value as Outcome;
  }
  return null;
}

function caption(t: I18n["t"], reason: string, detail: string): string {
  switch (reason) {
    case "stale":
      return t("Решения прогона изменились после загрузки. Список перечитан: проверьте находку и повторите.");
    case "invalid":
      return t("Решение отклонено: {message}", { message: detail });
    case "not_found":
      return t("Прогон не найден");
    case "unavailable":
    case "unavailable_command":
      return t("Запись решений недоступна в этой консоли");
    case "busy":
      return t("Занято: {command}", { command: detail });
    case "disconnected":
      return t("Связь прервалась: проверьте по списку, записано ли решение.");
    default:
      return t("Решение не записано: {message}", { message: detail || reason });
  }
}

export function useAdjudication(reload: () => void): Adjudication {
  const { client } = useConsole();
  const { t } = useI18n();
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState<DecisionNotice | null>(null);
  // The decision under way and its job id; "start" until the start reply names the job.
  const active = useRef<{ finding: string; job: string } | null>(null);
  const words = useRef({ t, reload });
  words.current = { t, reload };

  const finish = useCallback((kind: DecisionNotice["kind"], reason: string, detail = "") => {
    const finding = active.current?.finding ?? "";
    active.current = null;
    setRunning(false);
    const { t: tr } = words.current;
    setNotice({
      kind,
      reason,
      text: `${finding}: ${kind === "ok" ? tr("решение записано, отчёт пересчитан") : caption(tr, reason, detail)}`,
    });
  }, []);

  useEffect(() => {
    const stopJobs = client.subscribeJobs((event) => {
      const current = active.current;
      if (!current) return;
      if (event.type === "job-error" && event.request === "job.start" && current.job === "start") {
        finish("err", event.code, event.code === "busy" ? busyJob(event.message, event.jobId) : event.message);
        return;
      }
      if (event.type !== "job" || event.job.command_id !== ADJUDICATE_COMMAND) return;
      if (current.job === "start") current.job = event.job.id;
      if (event.job.id !== current.job || !event.job.done) return;
      const outcome = parseOutcome(event.job.output);
      if (outcome?.result === "changed") finish("ok", "changed");
      else finish("err", outcome?.reason ?? "write_failed", outcome?.message ?? event.job.error ?? "");
      words.current.reload();
    });
    // A start whose reply was lost names no job to follow, so nobody knows whether it ran.
    const stopClient = client.subscribe((event) => {
      if (event.type === "closed" && active.current?.job === "start") finish("err", "disconnected");
    });
    return () => {
      stopJobs();
      stopClient();
    };
  }, [client, finish]);

  const submit = useCallback(
    (decision: DecisionInput) => {
      if (active.current) return;
      setNotice(null);
      active.current = { finding: decision.finding, job: "start" };
      setRunning(true);
      if (!client.startJob({ command_id: ADJUDICATE_COMMAND, values: { ...decision } })) finish("err", "disconnected");
    },
    [client, finish],
  );

  return { running, notice, submit };
}
