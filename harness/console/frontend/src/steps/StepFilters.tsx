/* The sessions panel: every dispatch of the roster is a dispatch filter, the selects a ticket and
   a role filter. Only observed facts: a quiet dispatch is not reported as stopped. With
   `onMarkDelete` the task, batch and dispatch rows carry a trash icon, enabled by the server's
   `batch_deletable` only (#1355). */
import { useState } from "react";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { rosterRoles } from "../ws/steps";
import type { HeldStep, RosterDispatch, StepFilter } from "../ws/steps";
import {
  SESSION_LIMIT,
  STATUS_ICON,
  STATUS_LABEL,
  STATUS_TONE,
  ageMinutes,
  formatMinutes,
  roleIcon,
  roleName,
  sessionStatus,
  statusCounts,
  batchTarget,
  dispatchTarget,
  taskGroups,
  taskTarget,
} from "./ActivityViews";
import type { DeleteTarget, SessionStatus } from "./ActivityViews";
import { shortDispatch } from "../dispatchId";

const tone = (state: string): string =>
  state === "dispatched" || state === "working" ? "ok" : state === "failed" || state === "blocked" ? "err" : "";

/** Sessions by their newest activity first; equal times keep the roster order. Only the session
    the route shows by default uses this order: the list keeps the roster's task order. */
export function newestFirst(dispatches: readonly RosterDispatch[]): RosterDispatch[] {
  return dispatches
    .map((entry, index) => ({ entry, index, at: entry.last_event_at || entry.started_at }))
    .sort((a, b) => (a.at === b.at ? a.index - b.index : a.at < b.at ? 1 : -1))
    .map(({ entry }) => entry);
}

export function StepFilters({
  dispatches,
  steps,
  filter,
  onChange,
  status = "all",
  onStatus,
  now = Date.now(),
  tickets = [],
  ticket = null,
  onTicket,
  batch = null,
  onClearBatch,
  onMarkDelete,
  roster = dispatches,
}: {
  dispatches: readonly RosterDispatch[];
  steps: readonly HeldStep[];
  filter: StepFilter;
  onChange: (filter: StepFilter) => void;
  status?: "all" | SessionStatus;
  onStatus?: (status: "all" | SessionStatus) => void;
  now?: number;
  /** The tickets of the roster for the ticket picker; the dispatches are already narrowed to `ticket`. */
  tickets?: readonly string[];
  ticket?: string | null;
  onTicket?: (ticket: string | null) => void;
  /** The batch the dispatches are already narrowed to, shown as a chip that resets it. */
  batch?: string | null;
  onClearBatch?: () => void;
  /** Asks to mark a task, batch or dispatch for deletion; without it no trash icon is shown. */
  onMarkDelete?: (target: DeleteTarget) => void;
  /** The whole roster the task and batch trash targets list, unfiltered and unlimited. */
  roster?: readonly RosterDispatch[];
}) {
  const { t, language, state: stateText } = useI18n();
  const counts = statusCounts(dispatches);
  const [all, setAll] = useState(false);
  const matching = dispatches.filter(
    (entry) => (filter.role === null || entry.role === filter.role) && (status === "all" || sessionStatus(entry) === status),
  );
  const shown = all ? matching : matching.slice(0, SESSION_LIMIT);
  const chips: ["all" | SessionStatus, string][] = [
    ["all", t("Все")],
    ["running", t("Выполняется")],
    ["blocked", t("Заблокировано")],
    ["awaiting", t("Ждёт")],
  ];
  const trash = (target: DeleteTarget, label: string) =>
    onMarkDelete ? (
      <button
        type="button"
        className="icon-btn work-trash"
        data-trash={target.selector}
        data-target={target.value}
        disabled={!target.enabled}
        aria-label={label}
        title={target.enabled ? label : t("Удалить можно только закрытый batch")}
        onClick={() => onMarkDelete(target)}
      >
        <Icon name="trash" />
      </button>
    ) : null;
  const stepCounts = new Map<string, number>();
  for (const { step } of steps) {
    if (step.dispatch_id) stepCounts.set(step.dispatch_id, (stepCounts.get(step.dispatch_id) ?? 0) + 1);
  }
  return (
    <section className="panel work-sessions">
      <div className="panel-head">
        <h2>{t("Сессии")}</h2>
        <span className="small muted">{t("{shown} из {total}", { shown: shown.length, total: matching.length })}</span>
      </div>
      <div className="work-filters">
        <div className="chips" id="work-status-chips">
          {onStatus
            ? chips.map(([key, label]) => (
                <button
                  key={key}
                  className={`chip ${status === key ? "on" : ""}`}
                  type="button"
                  aria-pressed={status === key}
                  data-status={key}
                  onClick={() => onStatus(key)}
                >
                  {label} {counts[key]}
                </button>
              ))
            : null}
        </div>
        {batch && onClearBatch ? (
          <span className="chip on" id="work-batch-chip" data-batch={batch}>
            batch {batch}{" "}
            <button type="button" aria-label={t("Сбросить фильтр batch")} onClick={onClearBatch}>
              ×
            </button>
          </span>
        ) : null}
        {onTicket ? (
          <select
            id="work-ticket"
            aria-label={t("Выбрать задачу")}
            value={ticket ?? ""}
            onChange={(event) => onTicket(event.target.value || null)}
          >
            <option value="">{t("Все задачи")}</option>
            {tickets.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        ) : null}
        <select
          aria-label={t("Фильтр по роли")}
          value={filter.role ?? ""}
          onChange={(event) => onChange({ ...filter, role: event.target.value || null })}
        >
          <option value="">{t("Все роли")}</option>
          {rosterRoles(dispatches).map((role) => (
            <option key={role} value={role}>
              {roleName(role)}
            </option>
          ))}
        </select>
      </div>
      <div className="work-list">
        {shown.length === 0 ? <div className="work-empty">{t("Сессий пока нет")}</div> : null}
        {taskGroups(shown).map((group, index) => (
          <div key={`${group.ticket}-${index}`} data-task-group={group.ticket}>
            <div className="small work-head" data-task-title>
              <b>{group.ticket || t("Без задачи")}</b>
              {trash(taskTarget(group, roster), t("Пометить задачу на удаление"))}
            </div>
            {group.batches.map((batch) => (
              <div key={batch.batch_id} data-batch-group={batch.batch_id}>
                <div className="small muted work-head" data-batch-title>
                  <span>
                    {batch.branch || batch.batch_id}
                    {batch.batch_created_at ? ` · ${batch.batch_created_at.slice(0, 16).replace("T", " ")}` : ""}
                    {batch.batch_state === "deleting" ? (
                      <span className="work-deleting" data-batch-deleting>
                        {" · "}
                        {stateText("deleting")}
                      </span>
                    ) : null}
                  </span>
                  {trash(batchTarget(batch, roster), t("Пометить batch на удаление"))}
                </div>
                {batch.dispatches.map((entry) => {
                  const on = filter.dispatch === entry.dispatch_id;
                  const status = sessionStatus(entry);
                  return (
                    <div key={entry.dispatch_id} className="work-item">
                      <button
                        type="button"
                        className={`work-row ${on ? "on" : ""}`}
                        aria-pressed={on}
                        data-dispatch={entry.dispatch_id}
                        onClick={() => onChange({ ...filter, dispatch: on ? null : entry.dispatch_id })}
                      >
                        <span className="work-role">
                          <Icon name={roleIcon(entry.role)} />
                        </span>
                        <span className="work-row-main">
                          <b>
                            {entry.ticket ? `${entry.ticket} · ` : ""}
                            {shortDispatch(entry.dispatch_id)}
                          </b>
                          <small>
                            {roleName(entry.role)} · {entry.branch || entry.batch_id}
                          </small>
                        </span>
                        <span className={`work-status ${STATUS_TONE[status] || tone(entry.state)}`} data-state={entry.state}>
                          <Icon name={STATUS_ICON[status]} />{" "}
                          {status === "other" ? stateText(entry.state) : t(STATUS_LABEL[status])}
                          {entry.silent ? ` · ${t("тишина")}` : ""}
                        </span>
                        <span className="work-time" title={t("{count} шагов", { count: stepCounts.get(entry.dispatch_id) ?? 0 })}>
                          {formatMinutes(ageMinutes(entry.started_at, now), language)}
                        </span>
                      </button>
                      {trash(dispatchTarget(entry), t("Пометить dispatch на удаление"))}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        ))}
      </div>
      {matching.length > SESSION_LIMIT && (
        <button className="work-more" type="button" onClick={() => setAll(!all)}>
          {all ? t("Показать первые {count}", { count: SESSION_LIMIT }) : t("Показать все {count}", { count: matching.length })}
        </button>
      )}
      <div className="work-note">{t("Только наблюдаемые события; отсутствие события не доказывает остановку.")}</div>
    </section>
  );
}
