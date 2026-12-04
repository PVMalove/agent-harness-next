/* The sessions panel: every dispatch of the roster is a dispatch filter, the selects a ticket and
   a role filter. Only observed facts: a quiet dispatch is not reported as stopped. With
   `onMarkDelete` the picked task, each batch line and each dispatch row carry one trash icon, enabled by the server's
   `batch_deletable` only (#1355). Like the TUI, a batch is one header line (task · batch · created)
   and a session one row of status icon, role, dispatch, moment and run time (#1388). */
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { rosterRoles } from "../ws/steps";
import type { HeldStep, RosterDispatch, StepFilter } from "../ws/steps";
import {
  STATUS_ICON,
  STATUS_LABEL,
  STATUS_TONE,
  formatMinutes,
  isLive,
  ranMinutes,
  roleIcon,
  roleName,
  sessionMoment,
  sessionStatus,
  shortBatch,
  shortMoment,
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
  const shown = dispatches.filter(
    (entry) => (filter.role === null || entry.role === filter.role) && (status === "all" || sessionStatus(entry) === status),
  );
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
  // One trash per line: the task's sits beside its picker, so a batch line carries only its own.
  const taskOf = ticket ? taskGroups(roster.filter((entry) => entry.ticket === ticket))[0] : undefined;
  const stepCounts = new Map<string, number>();
  for (const { step } of steps) {
    if (step.dispatch_id) stepCounts.set(step.dispatch_id, (stepCounts.get(step.dispatch_id) ?? 0) + 1);
  }
  return (
    <section className="panel work-sessions">
      <div className="panel-head">
        <h2>{t("Сессии")}</h2>
        <span className="small muted">{t("{shown} из {total}", { shown: shown.length, total: dispatches.length })}</span>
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
                  aria-label={`${label} ${counts[key]}`}
                  title={label}
                  data-status={key}
                  onClick={() => onStatus(key)}
                >
                  {/* A status chip is its row icon and count, so the chips and pickers share one row. */}
                  {key === "all" ? label : <Icon name={STATUS_ICON[key]} />} {counts[key]}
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
        {ticket && taskOf ? trash(taskTarget(taskOf, roster), t("Пометить задачу на удаление")) : null}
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
            {group.batches.map((batch) => {
              const deleting = batch.batch_state === "deleting";
              const created = shortMoment(batch.batch_created_at);
              return (
                <div key={batch.batch_id} data-batch-group={batch.batch_id}>
                  <div className="small work-head" data-batch-title title={batch.branch || batch.batch_id}>
                    <span className="work-head-line">
                      <b data-task-title>{group.ticket || t("Без задачи")}</b>
                      {` · ${shortBatch(batch.batch_id)}`}
                      {created ? ` · ${created}` : ""}
                      {deleting ? (
                        <span className="work-deleting" data-batch-deleting title={stateText("deleting")}>
                          {" · "}
                          <Icon name="trash" />
                          <span className="sr-only">{stateText("deleting")}</span>
                        </span>
                      ) : null}
                    </span>
                    {trash(batchTarget(batch, roster), t("Пометить batch на удаление"))}
                  </div>
                  {batch.dispatches.map((entry) => {
                    const on = filter.dispatch === entry.dispatch_id;
                    const status = sessionStatus(entry);
                    const label = deleting ? stateText("deleting") : status === "other" ? stateText(entry.state) : t(STATUS_LABEL[status]);
                    return (
                      <div key={entry.dispatch_id} className="work-item">
                        <button
                          type="button"
                          className={`work-row ${on ? "on" : ""}`}
                          aria-pressed={on}
                          data-dispatch={entry.dispatch_id}
                          title={`${label} · ${entry.branch || entry.batch_id}`}
                          onClick={() => onChange({ ...filter, dispatch: on ? null : entry.dispatch_id })}
                        >
                          <span className={`work-status ${deleting ? "err" : STATUS_TONE[status] || tone(entry.state)}`} data-state={entry.state}>
                            <Icon name={deleting ? "trash" : STATUS_ICON[status]} />
                            <span className="sr-only">{label}</span>
                          </span>
                          <span className="work-role">
                            <Icon name={roleIcon(entry.role)} />
                          </span>
                          <span className="work-row-main">
                            <b>{roleName(entry.role)}</b> <small>{shortDispatch(entry.dispatch_id)}</small>
                          </span>
                          <span className="work-moment">{sessionMoment(entry)}</span>
                          <span
                            className={`work-time${entry.silent ? " silent" : ""}`}
                            title={t("{count} шагов", { count: stepCounts.get(entry.dispatch_id) ?? 0 })}
                          >
                            {isLive(entry) ? "" : `${t("шёл")} `}
                            {formatMinutes(ranMinutes(entry, now), language)}
                            {entry.silent ? ` · ${t("тишина")}` : ""}
                          </span>
                        </button>
                        {trash(dispatchTarget(entry), t("Пометить dispatch на удаление"))}
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <div className="work-note">{t("Только наблюдаемые события; отсутствие события не доказывает остановку.")}</div>
    </section>
  );
}
