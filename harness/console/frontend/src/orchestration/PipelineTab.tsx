/* «Конвейер» of the v4 Orchestration mockup: the role strip, the queue island with its pill tabs
   «Все тикеты» / «Batch» / «Dispatch» (the dispatch scope and role filters on the right) and the
   «Batch в конвейере» cards of compact equal height (RFC R7: `flex: none`). A row or card selects
   the batch that the Containers and Recovery tabs open; the card links switch to those tabs. */
import { useState } from "react";
import { PipeTabs } from "../ds";
import { useI18n } from "../i18n";
import { Icon } from "../icons";
import { href } from "../navigation";
import { roleIcon, roleName } from "../steps/ActivityViews";
import { shortDispatch } from "../dispatchId";
import { TabPanel } from "../views/Tabs";
import type { OrchestrationSnapshot, StageHead } from "../ws/ledger";
import { ACTIVE, ATTENTION, ageSeconds, batchDurationSeconds, batchStages, batchStatus, bugfixOf, newestFirst, segClass } from "./model";
import type { BatchStatus, DotTone } from "./model";
import { Dot, Island, Pill, Pulse, ScrollList } from "./ui";
import { BUGFIX_STAGE_LABELS, PROGRESS_WORDS, bugfixSegments } from "./progress";

const ROLES: readonly (readonly [role: string, roles: readonly string[]])[] = [
  ["architect", ["architect", "diagnostician"]],
  ["developer", ["developer", "conflict-resolver", "rebaser"]],
  ["review", ["review", "code-review"]],
  ["qa", ["qa"]],
];

export function RoleStrip({ data }: { data: OrchestrationSnapshot }) {
  const { t } = useI18n();
  return (
    <div className="ds-orch-roles" id="orch-stage-strip" aria-label={t("Этапы")} role="group">
      {ROLES.map(([role, names]) => {
        const stages = data.ledger.stages.filter((stage) => names.includes(stage.role));
        const active = stages.filter((stage) => ACTIVE.has(stage.state)).length;
        const attention = stages.filter((stage) => ATTENTION.has(stage.state)).length;
        return (
          <div className="ds-orch-role" key={role} data-role={role}>
            <span className="ds-orch-role-name">
              <span className="ds-orch-ico">
                <Icon name={roleIcon(role)} />
              </span>
              {roleName(role)}
            </span>
            <span className="ds-orch-role-count">
              {attention ? <Dot tone="err" label={t("Требует внимания")} /> : active ? <Pulse /> : <Dot tone="idle" />}
              {t("{count} активн.", { count: active })}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function StatusPill({ status, state }: { status: BatchStatus; state: string }) {
  const { t, state: stateText } = useI18n();
  return (
    <Pill tone={status.tone} live={status.live}>
      {status.gate ? t("ждёт гейта") : stateText(state)}
    </Pill>
  );
}

const dispatchTone = (stage: StageHead): DotTone =>
  ATTENTION.has(stage.state) ? "err" : ACTIVE.has(stage.state) ? "ok" : stage.report ? "idle" : "warn";

/** One row per ticket, its newest batch. */
export function ticketRows(data: OrchestrationSnapshot) {
  const batches = [...data.ledger.batches].sort((a, b) => newestFirst(a.created_at, b.created_at));
  return batches.filter((batch, index) => batches.findIndex((other) => (other.ticket || other.batch_id) === (batch.ticket || batch.batch_id)) === index);
}

type View = "tickets" | "batches" | "dispatch";

export function QueueIsland({ data, selected, onSelect, now = Date.now() }: { data: OrchestrationSnapshot; selected: string; onSelect: (batch: string) => void; now?: number }) {
  const { t, language, duration, state: stateText } = useI18n();
  const [view, setView] = useState<View>("tickets");
  const [scope, setScope] = useState<"all" | "active">("all");
  const [role, setRole] = useState("all");
  const stages = data.ledger.stages;
  const roles = [...new Set(stages.map((stage) => stage.role))].sort();
  const activeCount = stages.filter((stage) => ACTIVE.has(stage.state) || ATTENTION.has(stage.state)).length;
  const shown = stages.filter(
    (stage) => (scope === "all" || ACTIVE.has(stage.state) || ATTENTION.has(stage.state)) && (role === "all" || stage.role === role),
  );
  const tickets = ticketRows(data);
  const batches = [...data.ledger.batches].sort((a, b) => newestFirst(a.created_at, b.created_at));
  const clock = (iso: string) => {
    const at = Date.parse(iso);
    return Number.isNaN(at) ? "—" : new Intl.DateTimeFormat(language, { hour: "2-digit", minute: "2-digit", hour12: false }).format(at);
  };
  const tabs = [
    { id: "tickets", label: t("Все тикеты") },
    { id: "batches", label: "Batch" },
    { id: "dispatch", label: "Dispatch" },
  ];
  const pick = (batch: string, label: string) => (
    <button type="button" className="ds-orch-pick" aria-pressed={batch === selected} onClick={() => onSelect(batch)}>
      {label}
    </button>
  );
  return (
    <section className="ds-panel ds-orch-island ds-orch-queue" id="orch-dispatch">
      <div className="ds-orch-island-head ds-orch-queue-head">
        <PipeTabs id="orch-queue" label="Dispatch" tabs={tabs} value={view} onChange={(id) => setView(id as View)} />
        {view === "dispatch" ? (
          <span className="ds-orch-filters">
            <select className="ds-select ds-orch-select" aria-label={t("Охват")} value={scope} onChange={(event) => setScope(event.target.value as "all" | "active")}>
              <option value="all">{t("Все ({count})", { count: stages.length })}</option>
              <option value="active">{t("Активные ({count})", { count: activeCount })}</option>
            </select>
            <select className="ds-select ds-orch-select" aria-label={t("Роль dispatch")} value={role} onChange={(event) => setRole(event.target.value)}>
              <option value="all">{t("Все роли")}</option>
              {roles.map((name) => (
                <option key={name} value={name}>
                  {roleName(name)}
                </option>
              ))}
            </select>
          </span>
        ) : (
          <span className="ds-orch-island-meta" id="orch-queue-count">
            {t("{count} в выборке", { count: view === "tickets" ? tickets.length : batches.length })}
          </span>
        )}
      </div>
      <TabPanel id="orch-queue" tab="tickets" value={view} className="ds-orch-queue-panel">
        <ScrollList label={t("Все тикеты")} id="orch-tickets">
          {tickets.length === 0 ? (
            <p className="ds-empty">{data.history.unavailable || t("Batch в ledger нет")}</p>
          ) : (
            <table className="ds-orch-table ds-orch-table-fixed">
              <colgroup>
                <col className="ds-orch-col-ticket" />
                <col />
                <col className="ds-orch-col-stage" />
                <col className="ds-orch-col-status" />
                <col className="ds-orch-col-age" />
                <col className="ds-orch-col-age" />
              </colgroup>
              <thead>
                <tr>
                  <th scope="col">{t("Тикет")}</th>
                  <th scope="col">{t("Ветка")}</th>
                  <th scope="col">{t("Стадия / роль")}</th>
                  <th scope="col">{t("Статус")}</th>
                  <th scope="col">{t("Возраст")}</th>
                  <th scope="col">{t("Длительность")}</th>
                </tr>
              </thead>
              <tbody>
                {tickets.map((batch) => {
                  const last = batchStages(data, batch.batch_id)[0];
                  const bugfix = bugfixOf(data, batch.batch_id);
                  return (
                    <tr key={batch.batch_id} data-batch={batch.batch_id} className={batch.batch_id === selected ? "ds-orch-on" : undefined}>
                      <td className="ds-orch-strong ds-orch-mono">
                        {pick(batch.batch_id, batch.ticket || batch.batch_id)}
                      </td>
                      <td className="ds-orch-clip">
                        <div className="ds-orch-strong ds-orch-clip" title={t("Названия тикета в ledger нет: показан номер и ветка")}>{batch.branch || "—"}</div>
                        <div className="ds-orch-faint ds-orch-mono ds-orch-small ds-orch-clip">{batch.batch_id}</div>
                      </td>
                      <td className="ds-orch-clip">
                        {bugfix ? (
                          t(BUGFIX_STAGE_LABELS[bugfix.stage] ?? bugfix.stage)
                        ) : last ? (
                          <>
                            {roleName(last.role)} · <span className="ds-muted">{stateText(last.state)}</span>
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>
                        <StatusPill status={batchStatus(data, batch.batch_id, batch.state)} state={batch.state} />
                      </td>
                      <td className="ds-orch-faint ds-orch-mono ds-orch-nowrap">{duration(ageSeconds(batch.created_at, now))}</td>
                      <td className="ds-orch-faint ds-orch-mono ds-orch-nowrap">{duration(batchDurationSeconds(batch))}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </ScrollList>
      </TabPanel>
      <TabPanel id="orch-queue" tab="batches" value={view} className="ds-orch-queue-panel">
        <ScrollList label="Batch" id="orch-batch-list">
          {batches.length === 0 ? (
            <p className="ds-empty">{t("Batch в ledger нет")}</p>
          ) : (
            <table className="ds-orch-table ds-orch-table-fixed">
              <colgroup>
                <col className="ds-orch-col-batch" />
                <col />
                <col className="ds-orch-col-stage" />
                <col className="ds-orch-col-status" />
                <col className="ds-orch-col-time" />
              </colgroup>
              <thead>
                <tr>
                  <th scope="col">Batch</th>
                  <th scope="col">{t("Ветка")}</th>
                  <th scope="col">{t("Роли")}</th>
                  <th scope="col">{t("Статус")}</th>
                  <th scope="col">{t("Старт")}</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((batch) => {
                  // Oldest first: the icons read as the batch's route, one per dispatch.
                  const route = batchStages(data, batch.batch_id).reverse();
                  return (
                    <tr key={batch.batch_id} data-batch={batch.batch_id} className={batch.batch_id === selected ? "ds-orch-on" : undefined}>
                      <td className="ds-orch-strong ds-orch-mono" title={batch.batch_id}>
                        {pick(batch.batch_id, batch.batch_id.replace(/^batch-/, "").slice(0, 8))}
                      </td>
                      <td className="ds-orch-clip">
                        <b>{batch.ticket || "—"}</b> <span className="ds-muted">{batch.branch || "—"}</span>
                      </td>
                      <td className="ds-orch-clip">
                        <span className="ds-orch-route" role="img" aria-label={route.map((stage) => roleName(stage.role)).join(", ") || "—"}>
                          {route.length === 0
                            ? "—"
                            : route.map((stage) => (
                                <span key={stage.dispatch_id} className="ds-orch-ico ds-orch-ico-sm" data-tone={dispatchTone(stage)} title={`${roleName(stage.role)} · ${stateText(stage.state)}`}>
                                  <Icon name={roleIcon(stage.role)} />
                                </span>
                              ))}
                        </span>
                      </td>
                      <td>
                        <StatusPill status={batchStatus(data, batch.batch_id, batch.state)} state={batch.state} />
                      </td>
                      <td className="ds-orch-faint ds-orch-mono ds-orch-nowrap">{clock(batch.created_at)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </ScrollList>
      </TabPanel>
      <TabPanel id="orch-queue" tab="dispatch" value={view} className="ds-orch-queue-panel">
        <ScrollList label="Dispatch" id="orch-dispatch-list">
          {shown.length === 0 ? (
            <p className="ds-empty">{stages.length ? t("Dispatch с такими фильтрами нет") : t("Dispatch ещё не создавались")}</p>
          ) : (
            <table className="ds-orch-table ds-orch-table-fixed">
              <colgroup>
                <col />
                <col className="ds-orch-col-role" />
                <col className="ds-orch-col-status" />
                <col className="ds-orch-col-time" />
                <col className="ds-orch-col-time" />
              </colgroup>
              <thead>
                <tr>
                  <th scope="col">Dispatch</th>
                  <th scope="col">{t("Роль")}</th>
                  <th scope="col">{t("Статус")}</th>
                  <th scope="col">HB</th>
                  <th scope="col">
                    <span className="ds-sr">{t("Ход работы")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((stage) => (
                  <tr key={stage.dispatch_id} data-dispatch={stage.dispatch_id}>
                    <td className="ds-orch-clip">
                      <b className="ds-orch-mono" title={stage.dispatch_id}>
                        {shortDispatch(stage.dispatch_id)}
                      </b>{" "}
                      <span className="ds-muted">{stage.ticket || stage.batch_id}</span>
                    </td>
                    <td className="ds-orch-clip">
                      <span className="ds-orch-role-name">
                        <span className="ds-orch-ico ds-orch-ico-sm">
                          <Icon name={roleIcon(stage.role)} />
                        </span>
                        {roleName(stage.role)}
                      </span>
                    </td>
                    <td>
                      <Pill tone={dispatchTone(stage)} live={ACTIVE.has(stage.state)}>
                        {stateText(stage.state)}
                      </Pill>
                    </td>
                    <td className="ds-orch-faint ds-orch-mono ds-orch-nowrap" title={t("с последнего heartbeat или события")}>
                      {duration(ageSeconds(stage.heartbeat_at || stage.at, now)).split(" ").slice(0, 2).join(" ")}
                    </td>
                    <td className="ds-orch-end">
                      <a className="ds-orch-link" href={`${href("agent-activity")}?batch=${encodeURIComponent(stage.batch_id)}`}>
                        {t("Ход")} →
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </ScrollList>
      </TabPanel>
    </section>
  );
}

/** The stage segments of a bugfix batch in place of the role segments; the stage is the server's. */
function BugfixSegments({ stage, stages, state }: { stage: string; stages: readonly string[]; state: string }) {
  const { t } = useI18n();
  const segments = bugfixSegments({ stage, stages }, state);
  const word = (name: string) => t(BUGFIX_STAGE_LABELS[name] ?? name);
  return (
    <div className="ds-orch-segs" role="img" aria-label={segments.map((segment) => `${word(segment.stage)}: ${t(PROGRESS_WORDS[segment.status] ?? segment.status)}`).join(", ")}>
      {segments.map((segment) => (
        <span
          key={segment.stage}
          className={segClass(segment.status)}
          data-stage={segment.stage}
          data-status={segment.status}
          title={`${word(segment.stage)} · ${t(PROGRESS_WORDS[segment.status] ?? segment.status)}`}
        />
      ))}
    </div>
  );
}

/** «Batch в конвейере»: a compact card per batch of `batch list`, newest first. */
export function BatchIsland({
  data,
  selected,
  onSelect,
  onOpen,
  now = Date.now(),
}: {
  data: OrchestrationSnapshot;
  selected: string;
  onSelect: (batch: string) => void;
  onOpen: (tab: "containers" | "gates" | "logs", batch: string) => void;
  now?: number;
}) {
  const { t, duration, state: stateText } = useI18n();
  const batches = data.history.batches;
  return (
    <Island title={t("Batch в конвейере")} meta={<span className="ds-orch-mono">{t("{count} всего", { count: batches.length })}</span>} id="orch-batch-panel">
      <ScrollList label={t("Batch в конвейере")} id="orch-batch-cards" className="ds-orch-cards">
        {batches.length === 0 ? (
          <p className="ds-empty">{data.history.unavailable || t("Batch в ledger нет")}</p>
        ) : (
          batches.map((batch) => {
            const last = batchStages(data, batch.batch_id)[0];
            const status = batchStatus(data, batch.batch_id, batch.state);
            const beat = last ? last.heartbeat_at || last.at : "";
            const activity = `${href("agent-activity")}?batch=${encodeURIComponent(batch.batch_id)}`;
            const bugfix = bugfixOf(data, batch.batch_id);
            return (
              <article key={batch.batch_id} className={`ds-orch-card${batch.batch_id === selected ? " ds-orch-on" : ""}`} data-batch={batch.batch_id}>
                <div className="ds-orch-card-head">
                  <span className="ds-orch-mono ds-orch-faint ds-orch-small">{batch.batch_id}</span>
                  {bugfix && (
                    <span className="ds-orch-pill ds-orch-pill-sm" data-bugfix={bugfix.hotfix ? "hotfix" : "bugfix"}>
                      {bugfix.hotfix ? "hotfix" : "bugfix"}
                    </span>
                  )}
                  {bugfix && (
                    <span className="ds-orch-mono ds-orch-faint ds-orch-small ds-orch-clip" data-bugfix-target="" title={t("Цель bugfix")}>
                      {bugfix.target}
                    </span>
                  )}
                  <Pill tone={status.tone} live={status.live}>
                    {status.gate ? t("ждёт гейта") : stateText(batch.state)}
                  </Pill>
                </div>
                <h3 className="ds-orch-card-title">
                  <button type="button" aria-pressed={batch.batch_id === selected} onClick={() => onSelect(batch.batch_id)} title={t("Названия тикета в ledger нет: показан номер и ветка")}>
                    {`${batch.ticket || batch.batch_id} · ${batch.branch || "—"}`}
                  </button>
                </h3>
                <div className="ds-muted ds-orch-small ds-orch-card-meta">
                  {last ? `${roleName(last.role)} · heartbeat ${beat ? t("{age} назад", { age: duration(ageSeconds(beat, now)) }) : t("нет данных")}` : t("dispatch ещё не было")}
                </div>
                {bugfix ? (
                  <BugfixSegments stage={bugfix.stage} stages={bugfix.stages} state={batch.state} />
                ) : (
                  <div className="ds-orch-segs" role="img" aria-label={batch.progress.map((segment) => `${segment.role}: ${t(PROGRESS_WORDS[segment.status] ?? segment.status)}`).join(", ")}>
                    {batch.progress.map((segment) => (
                      <span
                        key={segment.role}
                        className={segClass(segment.status)}
                        data-status={segment.status}
                        title={`${segment.role} · ${t(PROGRESS_WORDS[segment.status] ?? segment.status)} · ${t("попытки")}: ${segment.attempts}`}
                      />
                    ))}
                  </div>
                )}
                <div className="ds-orch-card-foot">
                  <span className="ds-orch-mono ds-orch-faint">{last ? `${shortDispatch(last.dispatch_id)} · ${duration(ageSeconds(last.started_at || last.at, now))}` : "—"}</span>
                  <span className="ds-orch-card-links">
                    <a href={activity}>{t("Ход")} ›</a>
                    <button type="button" onClick={() => onOpen("containers", batch.batch_id)}>
                      {t("Контейнеры")}
                    </button>
                    <button type="button" onClick={() => onOpen("gates", batch.batch_id)}>
                      Recovery
                    </button>
                    <button type="button" onClick={() => onOpen("logs", batch.batch_id)}>
                      {t("Логи")}
                    </button>
                  </span>
                </div>
              </article>
            );
          })
        )}
      </ScrollList>
    </Island>
  );
}
