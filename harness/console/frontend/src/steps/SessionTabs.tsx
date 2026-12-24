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

const firstLine = (text: string) => text.split("\n", 1)[0] ?? "";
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

/** One tool call with the results that followed it. */
interface Turn {
  step: WorkerStepItem;
  results: WorkerStepItem[];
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
      found.push({ step, results: [] });
    }
  }
  return found;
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

/** «Сессия»: the open thread. Each step is a pin on one rail: a message under its role name, a tool
    call as its name and the first line of its result folded over the whole result, the outcome,
    an error, a permission wait and a QA stage in their tone, system notes muted. */
function Thread({
  session,
  steps,
  live,
  coalesceOutput,
  report,
  commits,
  prState,
  prUrl,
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
  footer: ReactNode;
}) {
  const { t } = useI18n();
  const log = useRef<HTMLDivElement | null>(null);
  const count = steps.steps.length;
  // The thread follows its newest step inside its own box; the page itself never scrolls.
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [count]);
  return (
    <>
      <div className="ds-aa-thread" id="work-chat" ref={log} role="log" aria-live="polite" aria-label={t("Сессия")} tabIndex={0} data-scroll="text">
        <StreamNote page={steps.page} error={steps.error} />
        {!count ? steps.page || steps.error ? <div className="ds-aa-empty">{t("Шагов пока нет")}</div> : <Loading /> : null}
        {turns(steps.steps, coalesceOutput).map(({ step, results }, index, all) => {
          const [, label, tone] = look(step.kind);
          if (step.kind === "output" || step.kind === "log") {
            // A run of messages names the role once, on its first message.
            const more = all[index - 1]?.step.kind === step.kind;
            return (
              <div className={`ds-aa-step${more ? " ds-aa-step-more" : ""}`} key={index} data-kind={step.kind}>
                <span className="ds-aa-pin ds-aa-pin-msg" aria-hidden="true" />
                {more ? null : (
                  <div className="ds-aa-step-meta">
                    <b>{roleName(dispatchRole(session))}</b>
                  </div>
                )}
                <div className="ds-aa-step-text">{step.kind === "output" ? <Markdown text={step.text} breaks /> : step.text}</div>
              </div>
            );
          }
          if (step.kind === "tool") {
            const [verb, callArg] = splitToolText(step.text);
            const text = results.map((item) => item.text).join("\n");
            const rows = text ? codeLines(text) : [];
            const added = rows.filter((row) => row.tone === "add").length;
            const deleted = rows.filter((row) => row.tone === "del").length;
            const argText = callArg || (rows.length ? toolSummaryLine(verb, text) : "");
            const head = (
              <>
                <span className={`ds-aa-verb ds-aa-verb-${VERB_TONE[verb] ?? "read"}`}>{verb}</span>
                <span className="ds-aa-arg">{argText}</span>
                <span className="ds-aa-delta">
                  {added ? <span className="ds-aa-add">+{added}</span> : null}
                  {deleted ? <span className="ds-aa-del">−{deleted}</span> : null}
                  {rows.length > 1 ? <span className="ds-aa-tag">{t("{count} строк", { count: rows.length })}</span> : null}
                </span>
              </>
            );
            return (
              <div className="ds-aa-step" key={index} data-kind={step.kind}>
                <span className="ds-aa-pin ds-aa-pin-tool" aria-hidden="true" />
                {rows.length ? (
                  <details className="ds-aa-tool">
                    <summary>
                      {head}
                      <span className="ds-aa-chev" aria-hidden="true">
                        ▸
                      </span>
                    </summary>
                    <div className="ds-aa-code">
                      {rows.map((row, line) => (
                        <div className={`ds-aa-cline ds-aa-cline-${row.tone}`} key={line}>
                          <span className="ds-aa-ln">{line + 1}</span>
                          <span className="ds-aa-sig">{SIGN[row.tone]}</span>
                          <span>{row.tone === "add" || row.tone === "del" ? row.text.slice(1) : row.text}</span>
                        </div>
                      ))}
                    </div>
                  </details>
                ) : (
                  <div className="ds-aa-tool-head">{head}</div>
                )}
              </div>
            );
          }
          if (["result", "error", "permission", "stage", "stage-result", "tool-result"].includes(step.kind)) {
            const name = step.kind === "permission" ? t("Ожидает решения") : step.kind === "result" ? t("Отчёт") : t(label);
            return (
              <div className="ds-aa-step" key={index} data-kind={step.kind}>
                <span className={`ds-aa-pin ds-aa-pin-${tone || "msg"}`} aria-hidden="true" />
                <div className="ds-aa-step-meta">
                  <b className={tone ? `ds-aa-tone-${tone}` : undefined}>{name}</b>
                </div>
                {step.kind === "result" ? (
                  <ReportBlock
                    role={session.role}
                    purpose={session.purpose}
                    report={report}
                    commits={commits}
                    session={session}
                    steps={steps.steps}
                    prState={prState}
                    prUrl={prUrl}
                    stepText={step.text}
                  />
                ) : (
                  <div className="ds-aa-step-text">{step.text}</div>
                )}
              </div>
            );
          }
          return (
            <div className="ds-aa-step ds-aa-step-note" key={index} data-kind={step.kind}>
              <span className="ds-aa-pin" aria-hidden="true" />
              <div className="ds-aa-step-meta">
                <b>{t(label)}</b>
              </div>
              <div className="ds-aa-step-text">{step.text}</div>
            </div>
          );
        })}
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
  const steps = useWorkerSteps(session);
  // One read after another: the server answers a request beyond its slots `busy` (useLazyScreen).
  const direct = isFastImplement(session);
  const stepsRead = steps.page !== null || steps.error !== null;
  const { context, error: contextError } = useWorkerContext(session.dispatch_id, stepsRead);
  const contextRead = context !== null || contextError !== null;
  const commits = useLazyScreen({ type: "batch.commits", params: { batch: session.batch_id } }, parseBatchCommits, contextRead && !direct, reload);
  const map = useLazyScreen(
    { type: "context_package.map", params: { batch: session.batch_id, dispatch_id: session.dispatch_id } },
    parseContextMap,
    commits.settled && !direct,
    reload,
  );
  const timeline = useLazyScreen({ type: "reports.timeline", params: { batch_id: session.batch_id } }, parseTimeline, map.settled && !direct, reload);
  const report = useLazyScreen({ type: "reports.report", params: { dispatch_id: session.dispatch_id } }, parseReport, timeline.settled && !direct, reload);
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
