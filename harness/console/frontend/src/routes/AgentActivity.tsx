/* «Ход работы», design v4 R6 (docs/rfc/web-console-v4.md §3): the header with the pill tabs
   «Обзор / Таймлайн / Статистика» and the refresh button; «Обзор» is two islands — the sessions
   grouped by batch on the left (compact status chips, task and role pickers, a trash icon on the
   batch header) and the selected session on the right (its route with the orange pulse and its
   tabs). Timeline and Statistics come from the ledger snapshot, the roster and the live feed.
   Native-permission decisions follow the session island. `?batch=<id>`, the link of an
   Orchestration batch card, narrows the sessions to that batch's dispatches until its chip is
   reset. On a desktop window the page fits the window: the lists and the open tab scroll inside
   their islands. Marking a batch for deletion runs `batch-mark-delete` through the command panel
   with the server's confirmation. */
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { DecisionPanel } from "../decisions/DecisionPanel";
import { Loading, PageHeader, PipeTabs, RefreshButton } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { useScreen } from "../screens/useScreen";
import { ActivityStats, ActivityTimeline } from "../steps/ActivityViews";
import type { DeleteTarget, SessionStatus } from "../steps/ActivityViews";
import { BatchDeleteConfirm, MARK_DELETE_COMMAND, markDeleteNotice, markDeleteRequest } from "../steps/BatchDelete";
import { SessionPanel } from "../steps/SessionTabs";
import { StepFilters, newestFirst } from "../steps/StepFilters";
import { useLiveSteps } from "../steps/useLiveSteps";
import { TabPanel } from "../views/Tabs";
import type { BatchCommits } from "../ws/batchCommits";
import type { LocalJob } from "../ws/jobs";
import { parseOrchestration } from "../ws/ledger";
import type { StepFilter } from "../ws/steps";

type Tab = "overview" | "timeline" | "stats";

export function AgentActivity() {
  const { t, section, tab: tabLabel } = useI18n();
  const live = useLiveSteps();
  // The first roster has not arrived: the sessions are loading, not absent.
  const rosterLoading = live.orchestration === null && live.error === null;
  const ledger = useScreen({ type: "orchestration.snapshot" }, parseOrchestration);
  const [filter, setFilter] = useState<StepFilter>({ dispatch: null, role: null });
  const [status, setStatus] = useState<"all" | SessionStatus>("all");
  const [tab, setTab] = useState<Tab>("overview");
  const [ticket, setTicket] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [params, setParams] = useSearchParams();
  // The commits each dispatch made, for the batches whose commits were read this visit.
  const [commits, setCommits] = useState<Record<string, number>>({});
  const [pending, setPending] = useState<DeleteTarget | null>(null);
  const [request, setRequest] = useState<RunRequest | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const batch = params.get("batch") || null;
  const now = Date.now();
  const inBatch = batch ? live.dispatches.filter((entry) => entry.batch_id === batch) : live.dispatches;
  const tickets = [...new Set(inBatch.map((entry) => entry.ticket).filter(Boolean))].sort((a, b) =>
    b.localeCompare(a, undefined, { numeric: true }),
  );
  const scoped = ticket ? inBatch.filter((entry) => entry.ticket === ticket) : inBatch;
  const ids = new Set(scoped.map((entry) => entry.dispatch_id));
  const steps = ticket || batch ? live.steps.filter(({ step }) => ids.has(step.dispatch_id ?? "")) : live.steps;
  const session = scoped.find((entry) => entry.dispatch_id === filter.dispatch) ?? newestFirst(scoped)[0] ?? null;
  // A dispatch marked for deletion leaves the roster: its selection is dropped with it.
  const selectedGone = filter.dispatch !== null && !live.dispatches.some((entry) => entry.dispatch_id === filter.dispatch);
  useEffect(() => {
    if (selectedGone) setFilter((current) => ({ ...current, dispatch: null }));
  }, [selectedGone]);
  // Refresh the ledger snapshot when a roster transition updates dispatch states or decisions.
  const rosterSig = live.dispatches.map((entry) => `${entry.dispatch_id}:${entry.state}:${entry.decision ?? ""}:${entry.batch_state}`).join("|");
  const prevRosterSigRef = useRef<string | null>(null);
  const ledgerSettled = ledger.data !== null || ledger.error !== null;
  const refreshLedger = ledger.refresh;
  useEffect(() => {
    if (live.orchestration === null) return;
    if (prevRosterSigRef.current === null) {
      prevRosterSigRef.current = rosterSig;
      return;
    }
    if (prevRosterSigRef.current !== rosterSig) {
      prevRosterSigRef.current = rosterSig;
      if (ledgerSettled) refreshLedger(true);
    }
  }, [live.orchestration, rosterSig, ledgerSettled, refreshLedger]);
  const onCommits = useCallback((data: BatchCommits) => {
    setCommits((current) => {
      const next = { ...current };
      for (const entry of data.dispatches) next[entry.dispatch_id] = entry.commits;
      return next;
    });
  }, []);
  const chooseTicket = (next: string | null) => {
    setTicket(next);
    setFilter({ ...filter, dispatch: null });
  };
  const clearBatch = () => {
    setParams({});
    setFilter({ ...filter, dispatch: null });
  };
  const refresh = () => {
    ledger.refresh(true);
    setReload((value) => value + 1);
  };
  const askDelete = (target: DeleteTarget) => {
    if (!target.enabled) return;
    setNotice(null);
    setPending(target);
  };
  const confirmDelete = (approvedBy: string, reason: string) => {
    if (!pending) return;
    setRequest(markDeleteRequest(pending, approvedBy, reason, t));
    setPending(null);
  };
  const onJobDone = (job: LocalJob) => {
    if (job.command_id !== MARK_DELETE_COMMAND) return;
    setNotice(markDeleteNotice(job, request?.values.batch ?? "", t));
    ledger.refresh(true);
  };
  const batchEntry = session ? (ledger.data?.ledger.batches.find((item) => item.batch_id === session.batch_id) ?? null) : null;
  const prState = batchEntry?.pr_state ?? null;
  const prUrl = batchEntry?.pr_url ?? "";
  const correlationFromQuery = params.get("correlation_id");
  const correlationFromSteps = (() => {
    if (correlationFromQuery) return correlationFromQuery;
    for (const { step } of steps) {
      if (step.origin !== "agent") continue;
      const match = /\b(?:correlation_id|corr)=([A-Za-z0-9._:-]+)/.exec(step.text);
      if (match?.[1]) return match[1];
    }
    return null;
  })();
  const logsQuery = new URLSearchParams({ tab: "logs" });
  const logsBatch = batch ?? session?.batch_id ?? null;
  if (logsBatch) logsQuery.set("batch", logsBatch);
  if (session?.dispatch_id) logsQuery.set("dispatch_id", session.dispatch_id);
  if (correlationFromSteps) logsQuery.set("correlation_id", correlationFromSteps);
  const logsHref = `${href("orchestration")}?${logsQuery.toString()}`;
  const tabs = [
    { id: "overview", label: tabLabel("Обзор") },
    { id: "timeline", label: t("Таймлайн") },
    { id: "stats", label: t("Статистика") },
  ];
  return (
    <div className="ds-page ds-fit ds-aa-page" data-section="Ход работы">
      <PageHeader
        title={section("Ход работы")}
        subtitle={t("Наблюдаемые шаги, роли и события. Внутренние рассуждения не отображаются.")}
        actions={
          <>
            <PipeTabs id="work" label={section("Ход работы")} value={tab} onChange={(id) => setTab(id as Tab)} tabs={tabs} />
            <a className="ds-btn" id="work-open-logs" href={logsHref}>
              {t("Логи")}
            </a>
            <RefreshButton className="ds-btn" id="work-refresh" loading={ledger.loading || rosterLoading} onClick={refresh}>
              {" "}{t("Обновить")}
            </RefreshButton>
          </>
        }
      />
      {live.error ? (
        <div className="ds-alert ds-alert-err" role="alert" data-code={live.error}>
          <div>
            <b>
              {t("Поток шагов не получен: {code}", { code: live.error })}
              {live.errorMessage ? ` (${live.errorMessage})` : ""}
            </b>
            <p>{t("Консоль переподключится сама; если ошибка повторяется, откройте Диагностику.")}</p>
          </div>
        </div>
      ) : null}
      <TabPanel id="work" tab="overview" value={tab} className="ds-tabpanel">
        <div className="ds-aa-grid">
          <StepFilters
            dispatches={scoped}
            steps={steps}
            filter={filter}
            onChange={setFilter}
            status={status}
            onStatus={setStatus}
            now={now}
            tickets={tickets}
            ticket={ticket}
            onTicket={chooseTicket}
            batch={batch}
            onClearBatch={clearBatch}
            onMarkDelete={askDelete}
            roster={live.dispatches}
            commits={commits}
            current={session?.dispatch_id ?? null}
            loading={rosterLoading}
            confirm={
              <>
                {pending ? <BatchDeleteConfirm target={pending} onConfirm={confirmDelete} onClose={() => setPending(null)} /> : null}
                {/* While the job runs, the command panel below shows it; a cancelled confirmation leaves nothing behind. */}
                {notice ? (
                  <p
                    className={`ds-aa-notice${notice.kind === "err" ? " ds-aa-tone-err" : ""}`}
                    role={notice.kind === "err" ? "alert" : "status"}
                    id="mark-delete-notice"
                    data-kind={notice.kind}
                  >
                    {notice.text}
                  </p>
                ) : null}
                {/* Mounted with the first marking only: its catalog and job reads take request slots. */}
                {request ? (
                  <div className="ds-legacy-island ds-aa-jobs">
                    <CommandPanel section="agent-activity" confirmAll listed={false} request={request} onJobDone={onJobDone} />
                  </div>
                ) : null}
              </>
            }
          />
          <div className="ds-aa-side">
            {session ? (
              <SessionPanel
                session={session}
                dispatches={live.dispatches}
                prState={prState}
                prUrl={prUrl}
                now={now}
                reload={reload}
                onCommits={onCommits}
              />
            ) : (
              <section className="ds-panel ds-aa-island ds-aa-session" id="work-session">
                {rosterLoading ? (
                  <Loading label={t("Загрузка сессий…")} />
                ) : (
                  <div className="ds-aa-empty">
                    {live.dispatches.length ? t("Выберите сессию слева.") : t("Сессий пока нет: маршрут появится, когда batch отправит первый worker.")}
                  </div>
                )}
              </section>
            )}
            {/* After the ledger read: four requests at once fill the connection, a fifth gets `busy`. */}
            {ledger.data || ledger.error ? <DecisionPanel kinds={["native-permission"]} hideWhenEmpty quietErrors /> : null}
          </div>
        </div>
      </TabPanel>
      {tab !== "overview" && ledger.error && !ledger.data ? (
        <p className="ds-alert ds-alert-err" role="alert" data-code={ledger.error.code}>
          {t("Снимок оркестрации не получен: {code}", { code: ledger.error.code })}
        </p>
      ) : null}
      <TabPanel id="work" tab="timeline" value={tab} className="ds-tabpanel">
        {tab === "timeline" ? <ActivityTimeline ledger={ledger.data?.ledger ?? null} now={now} /> : null}
      </TabPanel>
      <TabPanel id="work" tab="stats" value={tab} className="ds-tabpanel">
        {tab === "stats" ? <ActivityStats analytics={ledger.data?.analytics ?? null} steps={live.steps} dispatches={live.dispatches} now={now} /> : null}
      </TabPanel>
    </div>
  );
}
