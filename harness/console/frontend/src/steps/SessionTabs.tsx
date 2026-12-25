/* The session island of «Ход работы» (v4 R6, #1388): the session head (task · role, branch, run
   time, runtime), its batch route with the orange pulse on the working stage, and the session
   tabs. «Сессия» is the open thread of the dialogue without block frames, the tool output as a
   text-coloured diff without line fills; «События» one row per step with a kind filter;
   «Коммиты» the batch branch (batch.commits); «Repo Map» the map of the session's Context Package
   (context_package.map); «Хронология batch» the audit chronology of the batch; «Выполнение» what
   the ledger and the runtime observe of the execution; «Доступы» the launch facts and environment
   checks. The steps are read page by page (`worker.steps`) for any dispatch, a finished one too; a
   running one is read again every POLL_MS. Only allowlisted step kinds and texts arrive: never
   thinking, tool inputs or raw JSON. */
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Loading, PipeTabs } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { useConsole } from "../useConsole";
import { TabPanel } from "../views/Tabs";
import { parseBatchCommits } from "../ws/batchCommits";
import type { BatchCommits } from "../ws/batchCommits";
import { parseContextMap } from "../ws/contextMap";
import type { RosterDispatch } from "../ws/steps";
import type { WorkerContext, WorkerPage, WorkerStepItem } from "../ws/worker";
import { CommitsTab } from "./CommitsTab";
import { ExecutionPanel } from "./ExecutionPanel";
import { InProcessPanel } from "./InProcessPanel";
import { RepoMapTab, mapFiles } from "./RepoMapTab";
import { BatchEvents } from "./SessionEvents";
import { Markdown } from "../help/Markdown";
import { useLazyScreen } from "./useLazyScreen";
import { parseTimeline, parseReport } from "../ws/ledger";
import type { ReportBody } from "../ws/ledger";
import { ReportBlock } from "./ReportBlocks";
import { relativeToWorktree } from "./reportModel";
import {
  SessionRoute,
  dispatchRole,
  formatMinutes,
  isFastImplement,
  isLive,
  ranMinutes,
  roleName,
  runtimeName,
  runtimeSource,
  shortMoment,
} from "./ActivityViews";
import { shortDispatch } from "../dispatchId";

/** How often the steps of a running session are read again. */
export const POLL_MS = 2000;
/** The newest steps a session tab holds. */
export const HELD_STEPS = 500;

type Tab = "session" | "events" | "commits" | "repomap" | "timeline" | "execution" | "access";

/** Each step kind: its icon, its Russian label (the catalog translates it) and its tone. */
export const KIND_LOOK: Readonly<Record<string, readonly [icon: string, label: string, tone: string]>> = {
  output: ["activity", "вывод", ""],
  tool: ["terminal", "инструмент", "ok"],
  "tool-result": ["chevron", "результат", ""],
  result: ["check", "отчёт", "ok"],
  "check-result": ["check", "результат проверок", ""],
  "report-submit": ["check", "отправка отчёта", ""],
  error: ["x", "ошибка", "err"],
  stderr: ["warning", "stderr", "warn"],
  permission: ["lock", "разрешение", "warn"],
  stage: ["play", "стадия QA", "ok"],
  "stage-result": ["completed", "итог стадии", "ok"],
  system: ["info", "система", ""],
  log: ["terminal", "лог", ""],
  omitted: ["menu", "пропущено", ""],
};
const look = (kind: string) => KIND_LOOK[kind] ?? (["info", kind, ""] as const);

interface QaStageGroup {
  type: "qa-stage";
  name: string;
  lines: string[];
  resultText: string;
  hasError: boolean;
}

type ThreadEntry = { type: "turn"; turn: Turn } | QaStageGroup;

/** Groups container QA step streams (`stage` -> `output`/`log`/`stderr`/`error` -> `stage-result`)
    into single collapsible CI stage cards so stdout floods never bury the session rail. */
function groupThreadEntries(items: readonly Turn[]): ThreadEntry[] {
  const entries: ThreadEntry[] = [];
  let active: QaStageGroup | null = null;
  for (const turn of items) {
    const { kind, text } = turn.step;
    if (kind === "stage") {
      active = { type: "qa-stage", name: text.trim(), lines: [], resultText: "", hasError: false };
      entries.push(active);
      continue;
    }
    if (active && (kind === "output" || kind === "log" || kind === "stderr" || kind === "error")) {
      if (kind === "stderr" || kind === "error") active.hasError = true;
      for (let i = 0; i < turn.count; i += 1) active.lines.push(text);
      continue;
    }
    if (active && kind === "stage-result") {
      active.resultText = text.trim();
      active = null;
      continue;
    }
    active = null;
    entries.push({ type: "turn", turn });
  }
  return entries;
}

function QaStageCard({ group }: { group: QaStageGroup }) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const finished = Boolean(group.resultText);
  const bodyText = group.lines.join("\n");
  const autoOpen = group.hasError || (!finished && group.lines.length > 0);
  const copy = () => {
    void navigator.clipboard?.writeText(bodyText).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };
  return (
    <div
      className={`ds-aa-step ${finished ? "ds-aa-step-key" : "ds-aa-step-sub"}`}
      data-kind="stage"
      data-qa-stage-card={group.name}
      data-key-event={finished ? "true" : "false"}
    >
      <span className={`ds-aa-pin ${finished ? "ds-aa-pin-key" : "ds-aa-pin-sub"}`} aria-hidden="true" />
      <details className="ds-aa-fold ds-aa-qa-stage-card" open={autoOpen || undefined}>
        <summary>
          <span className="ds-aa-chev" aria-hidden="true">
            ▸
          </span>
          <span className="ds-aa-fold-title ds-aa-mono">{group.name || t("стадия QA")}</span>
          {group.resultText ? (
            <span className="ds-aa-fold-meta">{group.resultText}</span>
          ) : (
            <span className="ds-aa-fold-meta">{t("{count} строк", { count: group.lines.length })}</span>
          )}
        </summary>
        {group.lines.length > 0 ? (
          <div className="ds-aa-fold-body">
            <div className="ds-aa-term" data-term-output="true">
              <div className="ds-aa-term-head">
                <span className="ds-aa-term-meta">
                  <span>{t("{count} строк", { count: group.lines.length })}</span>
                </span>
                <button type="button" className="ds-aa-term-copy" onClick={copy}>
                  {copied ? "✓" : t("Копировать")}
                </button>
              </div>
              <pre className="ds-aa-term-body">{bodyText}</pre>
            </div>
          </div>
        ) : null}
      </details>
    </div>
  );
}

/** Key timeline events determined strictly by step kind (never by command text). */
export const KEY_STEP_KINDS: ReadonlySet<string> = new Set([
  "result",
  "check-result",
  "report-submit",
  "error",
  "stderr",
  "permission",
  "stage-result",
]);

/** Step kinds that should open immediately so blockers and errors are never hidden. */
const AUTO_OPEN_STEP_KINDS: ReadonlySet<string> = new Set(["error", "stderr", "permission"]);

/** The filters of the «События» tab, as the TUI names them. */
export const EVENT_FILTERS: readonly (readonly [id: string, label: string, kinds: readonly string[] | null])[] = [
  ["all", "Все события", null],
  ["output", "Вывод", ["output"]],
  ["tool", "Инструменты", ["tool", "tool-result"]],
  ["error", "Ошибки", ["error", "stderr"]],
  ["permission", "Разрешения", ["permission"]],
];

interface Steps {
  dispatchId: string | null;
  steps: WorkerStepItem[];
  page: WorkerPage | null;
  error: string | null;
}

/** The worker steps of one session: every page from the start of its log, then, while the session
    runs, the new pages every POLL_MS. A reconnect reads on from the offset already held. */
function useWorkerSteps(session: RosterDispatch | null): Steps {
  const { client } = useConsole();
  const dispatchId = session?.dispatch_id ?? null;
  const live = session ? isLive(session) : false;
  const [found, setFound] = useState<Steps>({ dispatchId: null, steps: [], page: null, error: null });
  useEffect(() => {
    setFound({ dispatchId, steps: [], page: null, error: null });
    if (dispatchId === null) return;
    let from = 0;
    let held: WorkerStepItem[] = [];
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = () => {
      timer = undefined;
      if (!client.readWorkerSteps(dispatchId, from) && live) timer = setTimeout(read, POLL_MS);
    };
    const later = () => {
      if (live && timer === undefined) timer = setTimeout(read, POLL_MS);
    };
    const stopWorker = client.subscribeWorker((event) => {
      if (event.type === "worker-page" && event.page.dispatch_id === dispatchId) {
        held = (event.page.reset ? event.page.steps : [...held, ...event.page.steps]).slice(-HELD_STEPS);
        from = event.page.offset;
        setFound({ dispatchId, steps: held, page: event.page, error: null });
        if (event.page.more) read();
        else later();
      } else if (event.type === "worker-error" && event.request === "worker.steps" && event.dispatchId === dispatchId) {
        setFound((current) => ({ ...current, error: event.code }));
        later();
      }
    });
    const stopClient = client.subscribe((event) => {
      if (event.type === "open") read();
    });
    read();
    return () => {
      stopWorker();
      stopClient();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [client, dispatchId, live]);
  return found.dispatchId === dispatchId ? found : { dispatchId, steps: [], page: null, error: null };
}

/** The launch facts of one session, read once per selection. */
function useWorkerContext(dispatchId: string | null, enabled: boolean): { context: WorkerContext | null; error: string | null } {
  const { client } = useConsole();
  const [found, setFound] = useState<{ dispatchId: string | null; context: WorkerContext | null; error: string | null }>({
    dispatchId: null,
    context: null,
    error: null,
  });
  useEffect(() => {
    if (dispatchId === null || !enabled) return;
    const stopWorker = client.subscribeWorker((event) => {
      if (event.type === "worker-context" && event.context.dispatch_id === dispatchId) {
        setFound({ dispatchId, context: event.context, error: null });
      } else if (event.type === "worker-error" && event.request === "worker.context" && event.dispatchId === dispatchId) {
        setFound({ dispatchId, context: null, error: event.code });
      }
    });
    const stopClient = client.subscribe((event) => {
      if (event.type === "open") client.readWorkerContext(dispatchId);
    });
    client.readWorkerContext(dispatchId);
    return () => {
      stopWorker();
      stopClient();
    };
  }, [client, dispatchId, enabled]);
  return found.dispatchId === dispatchId ? found : { context: null, error: null };
}

const firstLine = (text: string) => {
  for (const line of text.split("\n")) {
    const trimmed = line.trim();
    if (trimmed) return trimmed;
  }
  return "";
};
const toolSummaryLine = (name: string, text: string) => {
  const first = firstLine(text);
  return first.startsWith(`${name}: `) ? first.slice(name.length + 2) : first;
};
const splitToolText = (raw: string): readonly [name: string, arg: string] => {
  const idx = raw.indexOf(": ");
  return idx > 0 ? [raw.slice(0, idx), raw.slice(idx + 2)] : [raw, ""];
};
const SYNTHETIC_TURN_RESULTS: ReadonlySet<string> = new Set(["Turn end_turn", "Turn completed"]);

/** Why a session shows no steps, or what its steps are, in one muted line. */
function StreamNote({ page, error }: { page: WorkerPage | null; error: string | null }) {
  const { t } = useI18n();
  if (error) {
    return (
      <p className="ds-aa-banner ds-aa-banner-err" role="alert">
        <i className="ds-dot ds-dot-err" />
        {t("Шаги worker недоступны: {code}", { code: error })}
      </p>
    );
  }
  if (!page) return null;
  if (page.source === "plain") {
    return (
      <p className="ds-aa-banner">
        <i className="ds-dot" />
        {t("Структура недоступна: показан хвост обычного лога worker.")}
      </p>
    );
  }
  if (page.state === "unavailable" && page.message) {
    return (
      <p className="ds-aa-banner">
        <i className="ds-dot" />
        {page.message}
      </p>
    );
  }
  return null;
}

/** One tool call with the results that followed it, plus consecutive identical-step repeat count. */
interface Turn {
  step: WorkerStepItem;
  results: WorkerStepItem[];
  count: number;
}

function turns(steps: readonly WorkerStepItem[], coalesceOutput = false): Turn[] {
  const found: Turn[] = [];
  for (const step of steps) {
    const last = found.at(-1);
    if (step.kind === "tool-result" && last && (last.step.kind === "tool" || last.step.kind === "tool-result")) {
      last.results.push(step);
    } else if (coalesceOutput && step.kind === "output" && last && last.step.kind === "output") {
      // Antigravity streams output as small token fragments; join them into one readable block.
      last.step = { ...last.step, text: last.step.text + step.text };
    } else if (step.kind === "result" && last && last.step.kind === "output" && SYNTHETIC_TURN_RESULTS.has(step.text.trim())) {
      // Older Antigravity logs ended with a bare "Turn end_turn"; promote the final message to result.
      last.step = { kind: "result", text: last.step.text.trim() };
    } else if (step.kind === "result" && last && last.step.kind === "output" && last.step.text.trim() === step.text.trim()) {
      // Avoid repeating the final assistant message when both output and result carry it.
      last.step = step;
    } else {
      found.push({ step, results: [], count: 1 });
    }
  }
  const collapsed: Turn[] = [];
  for (const item of found) {
    // Drop whitespace-only ghost steps so empty dots/chevrons never interrupt the rail.
    if (item.step.kind !== "result" && !item.step.text.trim() && item.results.length === 0) {
      continue;
    }
    const prev = collapsed.at(-1);
    if (
      prev &&
      item.step.kind !== "result" &&
      prev.step.kind === item.step.kind &&
      prev.step.text === item.step.text &&
      prev.results.length === item.results.length &&
      prev.results.every((r, idx) => r.text === item.results[idx]?.text)
    ) {
      prev.count += item.count;
    } else {
      collapsed.push(item);
    }
  }
  return collapsed;
}

/** The tone of a tool's name: reading tools, editing tools and shell commands. */
const VERB_TONE: Readonly<Record<string, string>> = {
  Edit: "edit",
  MultiEdit: "edit",
  Write: "edit",
  NotebookEdit: "edit",
  apply_patch: "edit",
  edit_file: "edit",
  write_file: "edit",
  Bash: "bash",
  shell: "bash",
  exec: "bash",
  exec_command: "bash",
  run_command: "bash",
};

export type CodeLine = { tone: "hunk" | "add" | "del" | "ctx"; text: string };

/** The lines of a tool result; a unified diff (a hunk header or a `diff --git` line) gets its
    added, deleted and hunk lines marked, which colour only their text. */
export function codeLines(text: string): CodeLine[] {
  const rows = text.split("\n");
  const diff = rows.some((row) => row.startsWith("@@") || row.startsWith("diff --git"));
  return rows.map((row) => ({
    tone: !diff
      ? "ctx"
      : row.startsWith("@@")
        ? "hunk"
        : row.startsWith("+") && !row.startsWith("+++")
          ? "add"
          : row.startsWith("-") && !row.startsWith("---")
            ? "del"
            : "ctx",
    text: row,
  }));
}

const SIGN: Readonly<Record<CodeLine["tone"], string>> = { hunk: "", add: "+", del: "−", ctx: "" };

/** «Сессия»: compact timeline rail. Key events (by step kind) sit on the left with a filled
    light dot and bold text; regular steps indent ~18px right with a hollow dot and muted text
    that brightens on hover/focus. Consecutive identical steps collapse with a ×N badge. */
function Thread({
  session,
  steps,
  live,
  coalesceOutput,
  report,
  commits,
  prState,
  prUrl,
  worktree,
  footer,
}: {
  session: RosterDispatch;
  steps: Steps;
  live: boolean;
  coalesceOutput: boolean;
  report: ReportBody | null;
  commits: BatchCommits | null;
  prState: string | null;
  prUrl: string;
  worktree: string;
  footer: ReactNode;
}) {
  const { t } = useI18n();
  const log = useRef<HTMLDivElement | null>(null);
  const count = steps.steps.length;
  // The thread follows its newest step inside its own box; the page itself never scrolls.
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [count]);
  const items = turns(steps.steps, coalesceOutput);
  const entries = groupThreadEntries(items);
  const hasResultStep = items.some((item) => item.step.kind === "result");
  return (
    <>
      <div className="ds-aa-thread" id="work-chat" ref={log} role="log" aria-live="polite" aria-label={t("Сессия")} tabIndex={0} data-scroll="text">
        <StreamNote page={steps.page} error={steps.error} />
        {!count && !report ? steps.page || steps.error ? <div className="ds-aa-empty">{t("Шагов пока нет")}</div> : <Loading /> : null}
        {entries.map((entry, index) => {
          if (entry.type === "qa-stage") {
            return <QaStageCard key={`stage-${entry.name}-${index}`} group={entry} />;
          }
          const { step, results, count: repeatCount } = entry.turn;
          const [, label] = look(step.kind);
          const isKey = KEY_STEP_KINDS.has(step.kind);
          const stepClass = `ds-aa-step ${isKey ? "ds-aa-step-key" : "ds-aa-step-sub"}`;
          const pinClass = `ds-aa-pin ${isKey ? "ds-aa-pin-key" : "ds-aa-pin-sub"}`;
          const repeatBadge = repeatCount > 1 ? <span className="ds-aa-repeat" aria-label={t("Повторений: {count}", { count: repeatCount })}>×{repeatCount}</span> : null;

          if (step.kind === "result") {
            return (
              <div className={stepClass} key={index} data-kind={step.kind} data-key-event="true">
                <span className={pinClass} aria-hidden="true" />
                <div className="ds-aa-step-row ds-aa-step-key-row">
                  <span className="ds-aa-step-key-label">{t("Отчёт")} · {roleName(dispatchRole(session))}</span>
                  {repeatBadge}
                </div>
                <ReportBlock
                  role={session.role}
                  purpose={session.purpose}
                  report={report}
                  commits={commits}
                  session={session}
                  prState={prState}
                  prUrl={prUrl}
                  worktree={worktree}
                />
              </div>
            );
          }

          if (step.kind === "tool") {
            const [verb, callArg] = splitToolText(step.text);
            const resultText = results.map((item) => item.text).join("\n");
            const rows = resultText ? codeLines(resultText) : [];
            const added = rows.filter((row) => row.tone === "add").length;
            const deleted = rows.filter((row) => row.tone === "del").length;
            const rawArg = callArg || (rows.length ? toolSummaryLine(verb, resultText) : "");
            const displayArg = rawArg ? relativeToWorktree(rawArg, worktree) : "";
            const hasFull = Boolean(rawArg || resultText);
            const summaryContent = (
              <>
                <span className={`ds-aa-verb ds-aa-verb-${VERB_TONE[verb] ?? "read"}`}>{verb}</span>
                <span className="ds-aa-arg" title={rawArg || undefined}>
                  {displayArg}
                </span>
                {added || deleted ? (
                  <span className="ds-aa-delta">
                    {added ? <span className="ds-aa-add">+{added}</span> : null}
                    {deleted ? <span className="ds-aa-del">−{deleted}</span> : null}
                  </span>
                ) : null}
                {repeatBadge}
              </>
            );
            return (
              <div className={stepClass} key={index} data-kind={step.kind} data-key-event={isKey ? "true" : "false"}>
                <span className={pinClass} aria-hidden="true" />
                {hasFull ? (
                  <details className="ds-aa-tool ds-aa-row-fold">
                    <summary>
                      {summaryContent}
                      <span className="ds-aa-chev" aria-hidden="true">
                        ▸
                      </span>
                    </summary>
                    <div className="ds-aa-row-detail">
                      {callArg ? <pre className="ds-aa-stderr">{step.text}</pre> : null}
                      {rows.length ? (
                        <div className="ds-aa-code">
                          {rows.map((row, line) => (
                            <div className={`ds-aa-cline ds-aa-cline-${row.tone}`} key={line}>
                              <span className="ds-aa-ln">{line + 1}</span>
                              <span className="ds-aa-sig">{SIGN[row.tone]}</span>
                              <span>{row.tone === "add" || row.tone === "del" ? row.text.slice(1) : row.text}</span>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  </details>
                ) : (
                  <div className="ds-aa-tool-head">{summaryContent}</div>
                )}
              </div>
            );
          }

          const displayFull = relativeToWorktree(step.text, worktree);
          const summaryLine = firstLine(displayFull);
          const autoOpen = AUTO_OPEN_STEP_KINDS.has(step.kind);
          const keyLabel = step.kind === "permission" ? t("Ожидает решения") : isKey ? t(label) : "";

          return (
            <div className={stepClass} key={index} data-kind={step.kind} data-key-event={isKey ? "true" : "false"}>
              <span className={pinClass} aria-hidden="true" />
              <details className="ds-aa-row-fold" open={autoOpen || undefined}>
                <summary>
                  {keyLabel ? <span className="ds-aa-step-key-label">{keyLabel}</span> : null}
                  <span className="ds-aa-step-text ds-aa-step-gist" title={displayFull}>
                    {summaryLine}
                  </span>
                  {repeatBadge}
                  <span className="ds-aa-chev" aria-hidden="true">
                    ▸
                  </span>
                </summary>
                <div className="ds-aa-row-detail">
                  {step.kind === "output" ? (
                    <div className="ds-aa-step-full">
                      <Markdown text={step.text} breaks />
                    </div>
                  ) : (
                    <pre className="ds-aa-stderr">{step.text}</pre>
                  )}
                </div>
              </details>
            </div>
          );
        })}
        {!hasResultStep && report ? (
          <div className="ds-aa-step ds-aa-step-key" data-kind="result" data-key-event="true">
            <span className="ds-aa-pin ds-aa-pin-key" aria-hidden="true" />
            <div className="ds-aa-step-row ds-aa-step-key-row">
              <span className="ds-aa-step-key-label">
                {t("Отчёт")} · {roleName(dispatchRole(session))}
              </span>
            </div>
            <ReportBlock
              role={session.role}
              purpose={session.purpose}
              report={report}
              commits={commits}
              session={session}
              prState={prState}
              prUrl={prUrl}
              worktree={worktree}
            />
          </div>
        ) : null}
      </div>
      {live ? footer : null}
    </>
  );
}

/** The events a filter keeps, a tool call joined with its results. */
const eventTurns = (steps: Steps, filter: string, coalesceOutput = false) => {
  const kinds = EVENT_FILTERS.find(([id]) => id === filter)?.[2] ?? null;
  return turns(
    steps.steps.filter((step) => kinds === null || kinds.includes(step.kind)),
    coalesceOutput,
  );
};

/** «События»: the steps on a vertical rail. Each event is a muted head — its number, its kind and
    the tool it called — over the text it carries, up to three lines; a tool call holds what the
    tool returned, so it never reads as one word. */
function Events({ steps, filter, coalesceOutput }: { steps: Steps; filter: string; coalesceOutput: boolean }) {
  const { t } = useI18n();
  const shown = eventTurns(steps, filter, coalesceOutput);
  return (
    <div className="ds-aa-events" id="work-steps" tabIndex={0} role="region" aria-label={t("События")} data-scroll="list">
      <StreamNote page={steps.page} error={steps.error} />
      {shown.length === 0 ? <div className="ds-aa-empty">{t("Событий выбранного типа нет.")}</div> : null}
      <ol className="ds-aa-vtl">
        {shown.map(({ step, results }, index) => {
          const [icon, label, tone] = look(step.kind);
          const tool = step.kind === "tool";
          const body = tool ? results.map((item) => item.text).join("\n") : step.text;
          const lines = body.split("\n");
          return (
            <li className="ds-aa-vtl-item" key={index} data-kind={step.kind} title={body || undefined}>
              <span className={`ds-aa-vtl-node${tone ? ` ds-aa-vtl-${tone}` : ""}`} aria-hidden="true">
                <Icon name={icon} />
              </span>
              <div className="ds-aa-vtl-content">
                <div className="ds-aa-vtl-head">
                  <span className="ds-aa-vtl-title">
                    #{index + 1} · {t(label)}
                    {tool ? (
                      <>
                        {" · "}
                        <b>{step.text}</b>
                      </>
                    ) : null}
                  </span>
                </div>
                {body ? <div className="ds-aa-vtl-body">{lines.slice(0, 3).join("\n")}</div> : null}
                {lines.length > 3 ? <small className="ds-aa-note">{t("ещё {count} строк", { count: lines.length - 3 })}</small> : null}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

const CHECK_TONE: Readonly<Record<string, string>> = { ok: "ds-dot-ok", fail: "ds-dot-err", skipped: "" };
const CHECK_LABEL: Readonly<Record<string, string>> = { ok: "подтверждено", fail: "опровергнуто", skipped: "не проверено" };

/** «Доступы»: the launch facts of the TUI's context panel and its environment checks. */
function Access({ context, error, purpose }: { context: WorkerContext | null; error: string | null; purpose?: string | null }) {
  const { t } = useI18n();
  if (error) {
    return (
      <p className="ds-alert ds-alert-err" role="alert" data-code={error}>
        {t("Данные проверки не получены: {code}", { code: error })}
      </p>
    );
  }
  if (!context) return <Loading />;
  const rows: [string, string, string][] = [
    ...(context.failure_kind || context.failure_error
      ? [["Причина", context.failure_error || context.failure_kind, "err"] as [string, string, string]]
      : []),
    ["Dispatch", shortDispatch(context.dispatch_id), ""],
    ["Роль", roleName(dispatchRole({ role: context.role, purpose })) || "—", ""],
    ["Runtime", runtimeName(context.runtime) || "—", ""],
    ["Модель", context.model || "—", ""],
    ["Усилие", context.effort || "—", ""],
    ["Запуск", context.access_mode, ""],
    ["Сессия", context.runtime_session_id || t("не наблюдалась"), ""],
    ["Snapshot", context.snapshot_commit || t("не наблюдался"), ""],
    ["Worktree", context.worktree || "—", ""],
  ];
  return (
    <div className="ds-aa-facts-wrap" id="work-access" data-scroll="list" tabIndex={0} role="region" aria-label={t("Доступы")}>
      <dl className="ds-aa-facts">
        {rows.map(([label, value, tone]) => (
          <div className="ds-aa-fact" key={label}>
            <dt>{t(label)}</dt>
            <dd className={tone ? "ds-aa-tone-err" : undefined} title={value}>
              {value}
            </dd>
          </div>
        ))}
      </dl>
      <h3 className="ds-aa-sub">{t("Готовность окружения")}</h3>
      <ul className="ds-aa-readiness">
        {context.readiness.map((check) => (
          <li key={check.name} data-state={check.state} title={t(CHECK_LABEL[check.state] ?? check.state)}>
            <i className={`ds-dot ${CHECK_TONE[check.state] ?? ""}`} />
            {check.name}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SessionPanel({
  session,
  dispatches,
  prState,
  prUrl = "",
  now,
  reload,
  onCommits,
}: {
  session: RosterDispatch;
  dispatches: readonly RosterDispatch[];
  prState: string | null;
  prUrl?: string;
  now: number;
  /** A new value reads the commits, the map and the chronology again. */
  reload: number;
  onCommits?: (commits: BatchCommits) => void;
}) {
  const { t, language } = useI18n();
  const [tab, setTab] = useState<Tab>("session");
  const [filter, setFilter] = useState("all");
  const [liveReload, setLiveReload] = useState(0);
  const [reportRetry, setReportRetry] = useState(0);
  const steps = useWorkerSteps(session);
  const hasResultStep = steps.steps.some((step) => step.kind === "result" || step.kind === "report-submit");
  const liveSessionKey = `${session.state}|${session.decision ?? ""}|${session.batch_state}|${hasResultStep ? "1" : "0"}`;
  const prevSessionRef = useRef<{ dispatchId: string; key: string } | null>(null);
  const reportRetriesRef = useRef(0);
  useEffect(() => {
    const prev = prevSessionRef.current;
    if (!prev || prev.dispatchId !== session.dispatch_id) {
      prevSessionRef.current = { dispatchId: session.dispatch_id, key: liveSessionKey };
      reportRetriesRef.current = 0;
      return;
    }
    if (prev.key !== liveSessionKey) {
      prevSessionRef.current = { dispatchId: session.dispatch_id, key: liveSessionKey };
      reportRetriesRef.current = 0;
      setLiveReload((value) => value + 1);
    }
  }, [session.dispatch_id, liveSessionKey]);
  const sessionReload = reload + liveReload;
  // One read after another: the server answers a request beyond its slots `busy` (useLazyScreen).
  const direct = isFastImplement(session);
  const stepsRead = steps.page !== null || steps.error !== null;
  const { context, error: contextError } = useWorkerContext(session.dispatch_id, stepsRead);
  const contextRead = context !== null || contextError !== null;
  const commits = useLazyScreen({ type: "batch.commits", params: { batch: session.batch_id } }, parseBatchCommits, contextRead && !direct, sessionReload);
  const map = useLazyScreen(
    { type: "context_package.map", params: { batch: session.batch_id, dispatch_id: session.dispatch_id } },
    parseContextMap,
    commits.settled && !direct,
    reload,
  );
  const timeline = useLazyScreen({ type: "reports.timeline", params: { batch_id: session.batch_id } }, parseTimeline, map.settled && !direct, sessionReload);
  const report = useLazyScreen(
    { type: "reports.report", params: { dispatch_id: session.dispatch_id } },
    parseReport,
    timeline.settled && !direct,
    sessionReload + reportRetry,
  );
  useEffect(() => {
    if (report.data !== null) {
      reportRetriesRef.current = 0;
      return;
    }
    if (direct || !timeline.settled || !report.settled || report.error?.code !== "not_found") return;
    if (!hasResultStep && session.state !== "reported") return;
    if (reportRetriesRef.current >= 3) return;
    const timer = setTimeout(() => {
      reportRetriesRef.current += 1;
      setReportRetry((value) => value + 1);
    }, 1500);
    return () => clearTimeout(timer);
  }, [direct, hasResultStep, report.data, report.error?.code, report.settled, session.state, timeline.settled]);
  useEffect(() => {
    if (commits.data && onCommits) onCommits(commits.data);
  }, [commits.data, onCommits]);
  const live = isLive(session);
  const runtime = context?.runtime || session.runtime;
  const coalesceOutput = runtime === "antigravity" && steps.page?.source !== "stages" && session.role !== "qa";
  const source = steps.page?.source === "plain" ? "plain" : steps.page?.source === "structured" ? "structured" : runtimeSource(runtime);
  const executionEmpty = !session.observation && !session.execution;
  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: "session", label: t("Сессия"), count: steps.steps.length },
    { id: "events", label: t("События"), count: turns(steps.steps, coalesceOutput).length },
    ...(commits.data ? [{ id: "commits" as Tab, label: t("Коммиты"), count: commits.data.commits.length }] : [{ id: "commits" as Tab, label: t("Коммиты") }]),
    ...(map.data ? [{ id: "repomap" as Tab, label: "Repo Map", count: mapFiles(map.data) }] : [{ id: "repomap" as Tab, label: "Repo Map" }]),
    ...(timeline.data ? [{ id: "timeline" as Tab, label: t("Хронология batch"), count: timeline.data.events.length }] : [{ id: "timeline" as Tab, label: t("Хронология batch") }]),
    { id: "execution", label: t("Выполнение") },
    { id: "access", label: t("Доступы") },
  ];
  const footer = (
    <div className="ds-aa-live-foot" id="work-live">
      <span className="ds-aa-live-l">
        <i className="ds-dot ds-dot-ok ds-dot-live-pulse" />
        {t("Воркер активен · поток обновляется каждые 2 с")}
      </span>
      <span className="ds-aa-mono">{[runtime ? runtimeName(runtime) : null, context?.model || null].filter(Boolean).join(" · ")}</span>
    </div>
  );
  return (
    <section className="ds-panel ds-aa-island ds-aa-session" id="work-session" aria-label={t("Сессия {id}", { id: shortDispatch(session.dispatch_id) })}>
      <div className="ds-aa-sess-head">
        <div className="ds-aa-sess-title">
          <h2 className="ds-aa-h">
            {session.ticket || t("Без задачи")} · {roleName(dispatchRole(session))}
          </h2>
          {direct ? (
            <span className="ds-aa-fast-badge" data-fast-implement-badge="true">
              /fast-implement
            </span>
          ) : null}
          <span className="ds-aa-pill ds-aa-mono" title={session.branch || session.batch_id}>
            ⎇ {session.branch || "—"}
          </span>
          <span className="ds-aa-pill" id="work-time">
            {live ? "" : `${t("шёл")} `}
            {formatMinutes(ranMinutes(session, now), language)}
            {session.started_at ? ` · ${t("старт")} ${shortMoment(session.started_at)}` : ""}
          </span>
        </div>
        {runtime ? (
          <span className="ds-aa-pill" id="work-runtime" data-source={source ?? ""}>
            <i className={`ds-dot${source === "structured" ? " ds-dot-ok" : ""}`} />
            {runtimeName(runtime)}
          </span>
        ) : null}
      </div>
      {direct ? (
        <div className="ds-aa-route ds-aa-route-direct" id="work-route" data-fast-implement="true">
          <span className="ds-aa-fast-badge">/fast-implement</span>
          <span className="ds-aa-meta">{t("Без batch координатора")}</span>
        </div>
      ) : (
        <SessionRoute session={session} dispatches={dispatches} prState={prState} prUrl={prUrl} />
      )}
      <div className="ds-aa-tabs-bar">
        <PipeTabs id="work-session" label={t("Вкладки сессии")} value={tab} onChange={(id) => setTab(id as Tab)} tabs={tabs} />
        {tab === "events" ? (
          <div className="ds-aa-tab-tools">
            <select className="ds-aa-select ds-aa-select-auto" aria-label={t("Фильтр событий")} value={filter} onChange={(event) => setFilter(event.target.value)}>
              {EVENT_FILTERS.map(([id, label]) => (
                <option key={id} value={id}>
                  {t(label)}
                </option>
              ))}
            </select>
            <span className="ds-aa-meta ds-aa-mono">
              {t("{shown} из {total}", { shown: eventTurns(steps, filter, coalesceOutput).length, total: turns(steps.steps, coalesceOutput).length })}
            </span>
          </div>
        ) : null}
      </div>
      {tabs.map(({ id }) => (
        <TabPanel key={id} id="work-session" tab={id} value={tab} className="ds-aa-tab">
          {id === "session" ? (
            <Thread
              session={session}
              steps={steps}
              live={live}
              coalesceOutput={coalesceOutput}
              report={report.data}
              commits={commits.data}
              prState={prState}
              prUrl={prUrl}
              worktree={context?.worktree ?? ""}
              footer={footer}
            />
          ) : id === "events" ? (
            <Events steps={steps} filter={filter} coalesceOutput={coalesceOutput} />
          ) : id === "commits" ? (
            <CommitsTab session={session} data={commits.data} error={commits.error?.code ?? null} />
          ) : id === "repomap" ? (
            <RepoMapTab map={map.data} error={map.error?.code ?? null} />
          ) : id === "timeline" ? (
            <BatchEvents screen={timeline} />
          ) : id === "execution" ? (
            executionEmpty ? (
              <div className="ds-aa-empty">{t("Runtime не наблюдает это выполнение: dispatch не in-process и не под надзором runtime.")}</div>
            ) : (
              <div className="ds-aa-facts-wrap" data-scroll="list" tabIndex={0} role="region" aria-label={t("Выполнение")}>
                <InProcessPanel session={session} />
                <ExecutionPanel session={session} />
              </div>
            )
          ) : (
            <Access context={context} error={contextError} purpose={session.purpose} />
          )}
        </TabPanel>
      ))}
    </section>
  );
}
