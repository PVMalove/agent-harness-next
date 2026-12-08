/* The tabs of the selected session, as the TUI's work view has them (#1388): «Сессия» is the
   dialogue with the AI, «События» one row per step with a kind filter and its legend, «Хронология
   batch» the audit chronology of the batch, «Выполнение» what the ledger and the runtime observe of
   the execution, «Доступы» the launch facts and environment checks. The steps are read page by
   page (`worker.steps`) for any dispatch, a finished one too; a running one is read again every
   POLL_MS. Only allowlisted step kinds and texts arrive: never thinking, tool inputs or raw JSON. */
import { useEffect, useRef, useState } from "react";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { useConsole } from "../useConsole";
import { TabList, TabPanel } from "../views/Tabs";
import type { RosterDispatch } from "../ws/steps";
import type { WorkerContext, WorkerPage, WorkerStepItem } from "../ws/worker";
import { ExecutionPanel } from "./ExecutionPanel";
import { InProcessPanel } from "./InProcessPanel";
import { BatchEvents } from "./SessionEvents";
import { isLive, roleIcon, roleName } from "./ActivityViews";
import { shortDispatch } from "../dispatchId";

/** How often the steps of a running session are read again. */
export const POLL_MS = 2000;
/** The newest steps a session tab holds. */
export const HELD_STEPS = 500;

type Tab = "session" | "events" | "timeline" | "execution" | "access";

/** Each step kind: its icon, its Russian label (the catalog translates it) and its tone. */
export const KIND_LOOK: Readonly<Record<string, readonly [icon: string, label: string, tone: string]>> = {
  output: ["activity", "вывод", ""],
  tool: ["terminal", "инструмент", "info"],
  "tool-result": ["chevron", "результат", "muted"],
  result: ["check", "итог", "ok"],
  error: ["x", "ошибка", "err"],
  stderr: ["warning", "stderr", "warn"],
  permission: ["lock", "разрешение", "warn"],
  stage: ["play", "стадия QA", "info"],
  "stage-result": ["completed", "итог стадии", ""],
  system: ["info", "система", "muted"],
  log: ["terminal", "лог", "muted"],
  omitted: ["menu", "пропущено", "muted"],
};
const look = (kind: string) => KIND_LOOK[kind] ?? (["info", kind, "muted"] as const);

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
function useWorkerContext(dispatchId: string | null): { context: WorkerContext | null; error: string | null } {
  const { client } = useConsole();
  const [found, setFound] = useState<{ dispatchId: string | null; context: WorkerContext | null; error: string | null }>({
    dispatchId: null,
    context: null,
    error: null,
  });
  useEffect(() => {
    if (dispatchId === null) return;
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
  }, [client, dispatchId]);
  return found.dispatchId === dispatchId ? found : { context: null, error: null };
}

const firstLine = (text: string) => text.split("\n", 1)[0] ?? "";
const extraLines = (text: string) => Math.max(0, text.split("\n").length - 1);

/** Why a session shows no steps, or what its steps are, in one muted line. */
function StreamNote({ page, error }: { page: WorkerPage | null; error: string | null }) {
  const { t } = useI18n();
  if (error) return <p className="work-tab-note err">{t("Шаги worker недоступны: {code}", { code: error })}</p>;
  if (!page) return null;
  if (page.source === "plain") {
    return <p className="work-tab-note">{t("Структура недоступна: показан хвост обычного лога worker.")}</p>;
  }
  if (page.state === "unavailable" && page.message) return <p className="work-tab-note">{page.message}</p>;
  return null;
}

/** One tool call with the results that followed it. */
interface Turn {
  step: WorkerStepItem;
  results: WorkerStepItem[];
}

function turns(steps: readonly WorkerStepItem[]): Turn[] {
  const found: Turn[] = [];
  for (const step of steps) {
    const last = found.at(-1);
    if (step.kind === "tool-result" && last && (last.step.kind === "tool" || last.step.kind === "tool-result")) {
      last.results.push(step);
    } else {
      found.push({ step, results: [] });
    }
  }
  return found;
}

/** «Сессия»: the dialogue as a console — the AI's messages as plain lines, a run of them under one
    role mark, a tool call as a compact line with its result folded beside it, the outcome and errors
    marked by their tone, system notes muted. */
function Chat({ session, steps }: { session: RosterDispatch; steps: Steps }) {
  const { t } = useI18n();
  const log = useRef<HTMLDivElement | null>(null);
  const count = steps.steps.length;
  // The chat follows its newest message inside its own box; the page itself never scrolls.
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [count]);
  if (!count) {
    return (
      <>
        <StreamNote page={steps.page} error={steps.error} />
        <div className="work-empty">{steps.page || steps.error ? t("Шагов пока нет") : t("Загрузка…")}</div>
      </>
    );
  }
  return (
    <div className="work-chat" id="work-chat" ref={log} role="log" aria-live="polite" aria-label={t("Сессия")}>
      <StreamNote page={steps.page} error={steps.error} />
      {turns(steps.steps).map(({ step, results }, index, all) => {
        const [icon, label, tone] = look(step.kind);
        if (step.kind === "output") {
          // A run of messages shows the role mark once, on its first line.
          const more = all[index - 1]?.step.kind === "output";
          return (
            <div className={more ? "chat-msg more" : "chat-msg"} key={index} data-kind={step.kind}>
              <span className="chat-avatar" title={roleName(session.role)}>
                {more ? null : <Icon name={roleIcon(session.role)} />}
              </span>
              <div className="chat-bubble">{step.text}</div>
            </div>
          );
        }
        if (step.kind === "tool") {
          return (
            <div className="chat-tool" key={index} data-kind={step.kind}>
              <span className="chat-tool-head">
                <Icon name={icon} /> <b>{step.text}</b>
              </span>
              {results.length ? (
                <details className="chat-tool-result">
                  <summary>
                    {firstLine(results[0]!.text) || t("результат")}
                    {results.length > 1 || extraLines(results[0]!.text)
                      ? ` · ${t("ещё {count} строк", { count: results.reduce((sum, item) => sum + item.text.split("\n").length, 0) - 1 })}`
                      : ""}
                  </summary>
                  <pre>{results.map((item) => item.text).join("\n")}</pre>
                </details>
              ) : null}
            </div>
          );
        }
        if (step.kind === "result" || step.kind === "error") {
          return (
            <div className={`chat-card ${tone}`} key={index} data-kind={step.kind}>
              <span className="chat-card-head">
                <Icon name={icon} /> {t(label)}
              </span>
              <div className="chat-bubble">{step.text}</div>
            </div>
          );
        }
        if (step.kind === "stage") {
          return (
            <div className="chat-stage" key={index} data-kind={step.kind}>
              <Icon name={icon} /> {step.text}
            </div>
          );
        }
        return (
          <div className={`chat-note ${tone}`} key={index} data-kind={step.kind}>
            <Icon name={icon} /> <span>{step.text}</span>
          </div>
        );
      })}
    </div>
  );
}

/** The events a filter keeps, a tool call joined with its results. */
const eventTurns = (steps: Steps, filter: string) => {
  const kinds = EVENT_FILTERS.find(([id]) => id === filter)?.[2] ?? null;
  return turns(steps.steps.filter((step) => kinds === null || kinds.includes(step.kind)));
};

/** The «События» filter and its count, on the right of the session tabs as on «Оркестрация». */
function EventTools({ steps, filter, onFilter }: { steps: Steps; filter: string; onFilter: (filter: string) => void }) {
  const { t } = useI18n();
  return (
    <div className="work-tab-tools">
      <select aria-label={t("Фильтр событий")} value={filter} onChange={(event) => onFilter(event.target.value)}>
        {EVENT_FILTERS.map(([id, label]) => (
          <option key={id} value={id}>
            {t(label)}
          </option>
        ))}
      </select>
      <span className="small muted">{t("{shown} из {total}", { shown: eventTurns(steps, filter).length, total: turns(steps.steps).length })}</span>
    </div>
  );
}

/** «События»: the steps as a timeline, as «Отчёты» shows a batch (#1388). Each event is a muted
    head — its number, its kind's mark and name, the tool it called — over the text it carries, up
    to three lines; a tool call holds what the tool returned, so it never reads as one word. */
function Events({ steps, filter }: { steps: Steps; filter: string }) {
  const { t } = useI18n();
  const shown = eventTurns(steps, filter);
  return (
    <div className="work-step-events">
      <StreamNote page={steps.page} error={steps.error} />
      <div className="work-events" id="work-steps" tabIndex={0} role="region" aria-label={t("События")}>
      {shown.length === 0 ? <div className="work-empty">{t("Событий нет.")}</div> : null}
      <ol className="timeline work-timeline">
        {shown.map(({ step, results }, index) => {
          const [icon, label, tone] = look(step.kind);
          const tool = step.kind === "tool";
          const body = tool ? results.map((item) => item.text).join("\n") : step.text;
          const lines = body.split("\n");
          return (
            <li className={`work-event ${tone}`} key={index} data-kind={step.kind} title={body || undefined}>
              <small className="work-event-head">
                <span className={`work-kind ${tone}`}>
                  <Icon name={icon} />
                </span>
                {index + 1} · {t(label)}
                {tool ? (
                  <>
                    {" · "}
                    <b>{step.text}</b>
                  </>
                ) : null}
              </small>
              {body ? <span className="work-event-text">{lines.slice(0, 3).join("\n")}</span> : null}
              {lines.length > 3 ? <small>{t("ещё {count} строк", { count: lines.length - 3 })}</small> : null}
            </li>
          );
        })}
      </ol>
      </div>
    </div>
  );
}

const CHECK_ICON: Readonly<Record<string, string>> = { ok: "check", fail: "x", skipped: "clock" };
const CHECK_LABEL: Readonly<Record<string, string>> = { ok: "подтверждено", fail: "опровергнуто", skipped: "не проверено" };
const RUNTIMES: Readonly<Record<string, string>> = { claude: "Claude Code", codex: "Codex" };

/** «Доступы»: the launch facts of the TUI's context panel and its environment checks. */
function Access({ dispatchId }: { dispatchId: string }) {
  const { t } = useI18n();
  const { context, error } = useWorkerContext(dispatchId);
  if (error) {
    return (
      <p className="command-refusal err" role="alert" data-code={error}>
        {t("Данные проверки не получены: {code}", { code: error })}
      </p>
    );
  }
  if (!context) return <div className="work-empty">{t("Загрузка…")}</div>;
  const rows: [string, string, string][] = [
    ...(context.failure_kind || context.failure_error
      ? [["Причина", context.failure_error || context.failure_kind, "err"] as [string, string, string]]
      : []),
    ["Dispatch", shortDispatch(context.dispatch_id), "accent"],
    ["Роль", roleName(context.role) || "—", ""],
    ["Runtime", RUNTIMES[context.runtime] ?? (context.runtime || "—"), ""],
    ["Модель", context.model || "—", ""],
    ["Усилие", context.effort || "—", "muted"],
    ["Запуск", context.access_mode, context.access_mode === "container" ? "accent" : "muted"],
    ["Сессия", context.runtime_session_id || t("не наблюдалась"), "muted"],
    ["Snapshot", context.snapshot_commit || t("не наблюдался"), ""],
    ["Worktree", context.worktree || "—", "muted"],
  ];
  return (
    <div className="work-access" id="work-access">
      <dl className="work-access-facts">
        {rows.map(([label, value, tone]) => (
          <div key={label}>
            <dt>{t(label)}</dt>
            <dd className={tone}>{value}</dd>
          </div>
        ))}
      </dl>
      <h3>{t("Готовность окружения")}</h3>
      <ul className="work-readiness">
        {context.readiness.map((check) => (
          <li key={check.name} data-state={check.state} title={t(CHECK_LABEL[check.state] ?? check.state)}>
            <span className={`work-kind ${check.state === "ok" ? "ok" : check.state === "fail" ? "err" : "muted"}`}>
              <Icon name={CHECK_ICON[check.state] ?? "info"} />
            </span>{" "}
            {check.name}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SessionTabs({ session }: { session: RosterDispatch | null }) {
  const { t } = useI18n();
  const [tab, setTab] = useState<Tab>("session");
  const [filter, setFilter] = useState("all");
  const steps = useWorkerSteps(session);
  const tabs: [Tab, string][] = [
    ["session", t("Сессия")],
    ["events", t("События")],
    ["timeline", t("Хронология batch")],
    ["execution", t("Выполнение")],
    ["access", t("Доступы")],
  ];
  const executionEmpty = session && !session.observation && !session.execution;
  return (
    <div className="work-session-tabs" id="work-session">
      <div className="work-session-head">
        <TabList id="work-session" label={t("Вкладки сессии")} className="orch-tabbar work-session-tabbar" tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
        {session && tab === "events" ? <EventTools steps={steps} filter={filter} onFilter={setFilter} /> : null}
      </div>
      {tabs.map(([id]) => (
        <TabPanel key={id} id="work-session" tab={id} value={tab} className="work-session-panel">
          {!session ? (
            <div className="work-empty">{t("Выберите сессию слева.")}</div>
          ) : id === "session" ? (
            <Chat session={session} steps={steps} />
          ) : id === "events" ? (
            <Events steps={steps} filter={filter} />
          ) : id === "timeline" ? (
            <BatchEvents key={session.batch_id} batchId={session.batch_id} />
          ) : id === "execution" ? (
            executionEmpty ? (
              <div className="work-empty">{t("Runtime не наблюдает это выполнение: dispatch не in-process и не под надзором runtime.")}</div>
            ) : (
              <>
                <InProcessPanel session={session} />
                <ExecutionPanel session={session} />
              </>
            )
          ) : (
            <Access key={session.dispatch_id} dispatchId={session.dispatch_id} />
          )}
        </TabPanel>
      ))}
    </div>
  );
}
