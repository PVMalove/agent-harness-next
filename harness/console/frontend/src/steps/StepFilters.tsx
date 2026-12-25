/* The «Сессии» island of «Ход работы» (v4 R6): compact status chips (all, ▷ running, ⊗ blocked,
   ◎ awaiting), the task and role pickers, then the sessions grouped by batch. A batch is one header
   line (task · batch · created) whose trash icon appears on hover of that header only, enabled by
   the server's `batch_deletable` (#1355); a session is one row of status icon, role, dispatch,
   runtime and log kind, the commits it made (`⎇ N`: the roster's count, or the batch's commits once
   they were read) and its run time. Only observed facts: a quiet dispatch is not reported as stopped. */
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Loading } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { rosterRoles } from "../ws/steps";
import type { HeldStep, RosterDispatch, StepFilter } from "../ws/steps";
import {
  STATUS_ICON,
  STATUS_LABEL,
  STATUS_TONE,
  batchTarget,
  dispatchRole,
  formatMinutes,
  isCompletedDispatch,
  isFastImplement,
  isLive,
  ranMinutes,
  roleIcon,
  roleName,
  runtimeName,
  runtimeSource,
  sessionMoment,
  sessionStatus,
  shortBatch,
  shortMoment,
  statusCounts,
  taskGroups,
} from "./ActivityViews";
import type { DeleteTarget, SessionStatus } from "./ActivityViews";
import { shortDispatch } from "../dispatchId";

/** Sessions by their newest activity first; equal times keep the roster order. Only the session
    the route shows by default uses this order: the list keeps the roster's task order. */
export function newestFirst(dispatches: readonly RosterDispatch[]): RosterDispatch[] {
  return dispatches
    .map((entry, index) => ({ entry, index, at: entry.last_event_at || entry.started_at }))
    .sort((a, b) => (a.at === b.at ? a.index - b.index : a.at < b.at ? 1 : -1))
    .map(({ entry }) => entry);
}

const CHIPS: ["all" | Exclude<SessionStatus, "other">, string][] = [
  ["all", "Все"],
  ["running", "Выполняется"],
  ["blocked", "Заблокировано"],
  ["awaiting", "Ждёт решения"],
];

const COLLAPSED_BATCHES_KEY = "harness-console-collapsed-batches";

function loadCollapsedBatches(): Set<string> {
  try {
    const raw = window.localStorage.getItem(COLLAPSED_BATCHES_KEY);
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? new Set(parsed.filter((item): item is string => typeof item === "string")) : new Set();
  } catch {
    return new Set();
  }
}

function saveCollapsedBatches(collapsed: ReadonlySet<string>): void {
  try {
    window.localStorage.setItem(COLLAPSED_BATCHES_KEY, JSON.stringify([...collapsed]));
  } catch {
    // Storage may be unavailable in private browsing or restricted contexts.
  }
}

function downloadFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const match = /filename="([^"]+)"/i.exec(header) ?? /filename=([^\s;]+)/i.exec(header);
  return match?.[1] || fallback;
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
  commits = {},
  confirm,
  current = null,
  loading = false,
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
  /** Asks to mark a batch for deletion; without it no trash icon is shown. */
  onMarkDelete?: (target: DeleteTarget) => void;
  /** The whole roster the batch trash target lists, unfiltered and unlimited. */
  roster?: readonly RosterDispatch[];
  /** dispatch id -> its commits in the batch branch, for the batches whose commits were read. */
  commits?: Readonly<Record<string, number>>;
  /** The inline deletion confirmation, shown above the list. */
  confirm?: ReactNode;
  /** The dispatch the session island shows, chosen or by default; its row is marked and kept in view. */
  current?: string | null;
  /** The first roster has not arrived yet: the list shows the loading indicator, not «no sessions». */
  loading?: boolean;
}) {
  const { t, language, state: stateText } = useI18n();
  const counts = statusCounts(dispatches);
  const shown = dispatches.filter(
    (entry) => (filter.role === null || dispatchRole(entry) === filter.role) && (status === "all" || sessionStatus(entry) === status),
  );
  const roleOptions = [...new Set([...rosterRoles(dispatches), ...dispatches.map(dispatchRole)])].filter(
    (role) => role !== "developer" || dispatches.some((entry) => dispatchRole(entry) === "developer"),
  );
  const list = useRef<HTMLDivElement | null>(null);
  const [collapsedBatches, setCollapsedBatches] = useState<Set<string>>(loadCollapsedBatches);
  const [downloadingBatch, setDownloadingBatch] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const toggleBatch = (batchKey: string) => {
    setCollapsedBatches((prev) => {
      const next = new Set(prev);
      if (next.has(batchKey)) next.delete(batchKey);
      else next.add(batchKey);
      saveCollapsedBatches(next);
      return next;
    });
  };
  const downloadBatch = async (batchId: string) => {
    setDownloadError(null);
    setDownloadingBatch(batchId);
    try {
      const response = await fetch(`/api/batches/${encodeURIComponent(batchId)}/logs.zip`, {
        credentials: "same-origin",
      });
      if (!response.ok) {
        setDownloadError(
          t("Не удалось скачать логи batch {batch}: HTTP {status}", { batch: batchId, status: response.status }),
        );
        return;
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = downloadFilename(response.headers.get("content-disposition"), `batch-${batchId}-logs.zip`);
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch {
      setDownloadError(t("Не удалось скачать логи batch {batch}: ошибка сети", { batch: batchId }));
    } finally {
      setDownloadingBatch((current) => (current === batchId ? null : current));
    }
  };
  useEffect(() => {
    if (!current) return;
    const row = list.current?.querySelector<HTMLElement>(`[data-dispatch="${CSS.escape(current)}"]`);
    row?.scrollIntoView?.({ block: "nearest" });
  }, [current]);
  const stepCounts = new Map<string, number>();
  for (const { step } of steps) {
    if (step.dispatch_id) stepCounts.set(step.dispatch_id, (stepCounts.get(step.dispatch_id) ?? 0) + 1);
  }
  return (
    <section className="ds-panel ds-aa-island ds-aa-roster" id="work-sessions">
      <div className="ds-aa-island-head">
        <h2 className="ds-aa-h">{t("Сессии")}</h2>
        <span className="ds-aa-meta ds-aa-mono" id="work-shown">
          {t("{shown} из {total}", { shown: shown.length, total: dispatches.length })}
        </span>
      </div>
      <div className="ds-aa-filters">
        {onStatus ? (
          <div className="ds-aa-chips" id="work-status-chips" role="group" aria-label={t("Фильтр по статусу")}>
            {CHIPS.map(([key, label]) => (
              <button
                key={key}
                className={`ds-aa-chip${status === key ? " ds-on" : ""}`}
                type="button"
                aria-pressed={status === key}
                title={t(label)}
                data-status={key}
                onClick={() => onStatus(key)}
              >
                {key === "all" ? (
                  t(label)
                ) : (
                  <>
                    <Icon name={STATUS_ICON[key]} className={`ds-aa-chip-ic ds-aa-tone-${STATUS_TONE[key]}`} />
                    <span className="ds-sr">{t(label)}</span>
                  </>
                )}{" "}
                <em>{counts[key]}</em>
              </button>
            ))}
          </div>
        ) : null}
        {batch && onClearBatch ? (
          <span className="ds-aa-batch-chip" id="work-batch-chip" data-batch={batch}>
            batch {batch}
            <button type="button" aria-label={t("Сбросить фильтр batch")} onClick={onClearBatch}>
              ×
            </button>
          </span>
        ) : null}
        <div className="ds-aa-selects">
          {onTicket ? (
            <select
              id="work-ticket"
              className="ds-aa-select"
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
            className="ds-aa-select"
            aria-label={t("Фильтр по роли")}
            value={filter.role ?? ""}
            onChange={(event) => onChange({ ...filter, role: event.target.value || null })}
          >
            <option value="">{t("Все роли")}</option>
            {roleOptions.map((role) => (
              <option key={role} value={role}>
                {roleName(role)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {confirm}
      {downloadError ? (
        <p className="ds-aa-notice ds-aa-tone-err" role="alert" id="batch-download-notice">
          {downloadError}
        </p>
      ) : null}
      <div ref={list} className="ds-aa-list" id="work-list" data-scroll="list" tabIndex={0} role="region" aria-label={t("Сессии")}>
        {shown.length === 0 ? (
          loading ? (
            <Loading label={t("Загрузка сессий…")} />
          ) : (
            <div className="ds-aa-empty">{dispatches.length ? t("Подходящих сессий нет.") : t("Сессий пока нет")}</div>
          )
        ) : null}
        {taskGroups(shown).map((group, index) => (
          <div key={`${group.ticket}-${index}`} className="ds-aa-task" data-task-group={group.ticket}>
            {group.batches.map((item) => {
              const direct = item.dispatches.some(isFastImplement);
              const batchKey = direct && !item.batch_id ? `fast:${item.dispatches[0]?.dispatch_id ?? ""}` : item.batch_id;
              const deleting = !direct && item.batch_state === "deleting";
              const created = shortMoment(item.batch_created_at);
              const target = batchTarget(item, roster);
              const collapsed = collapsedBatches.has(batchKey);
              const batchLabel = item.batch_id || group.ticket || batchKey;
              return (
                <div key={batchKey} className="ds-aa-batch" data-batch-group={batchKey} data-fast-implement={direct ? "true" : undefined}>
                  <div className="ds-aa-batch-head" data-batch-title title={item.branch || item.batch_id || "/fast-implement"}>
                    <span className="ds-aa-batch-l">
                      <button
                        type="button"
                        className="ds-aa-batch-toggle"
                        data-batch-toggle={batchKey}
                        aria-expanded={!collapsed}
                        aria-label={collapsed ? t("Развернуть batch {batch}", { batch: batchLabel }) : t("Свернуть batch {batch}", { batch: batchLabel })}
                        title={collapsed ? t("Развернуть batch {batch}", { batch: batchLabel }) : t("Свернуть batch {batch}", { batch: batchLabel })}
                        onClick={() => toggleBatch(batchKey)}
                      >
                        <Icon name="chevron" />
                      </button>
                      <b data-task-title>{group.ticket || t("Без задачи")}</b>
                      {direct ? (
                        <span className="ds-aa-fast-badge" data-fast-implement-badge="true">
                          /fast-implement
                        </span>
                      ) : (
                        <span>
                          {shortBatch(item.batch_id)}
                          {created ? ` · ${created}` : ""}
                        </span>
                      )}
                      {deleting ? (
                        <span className="ds-aa-deleting" data-batch-deleting title={stateText("deleting")}>
                          <Icon name="trash" />
                          <span className="ds-sr">{stateText("deleting")}</span>
                        </span>
                      ) : null}
                    </span>
                    <span className="ds-aa-batch-actions">
                      {!direct && item.batch_id ? (
                        <button
                          type="button"
                          className="ds-aa-download"
                          data-download="batch"
                          data-target={item.batch_id}
                          disabled={downloadingBatch === item.batch_id}
                          aria-label={t("Скачать логи batch {batch}", { batch: item.batch_id })}
                          title={t("Скачать полный лог batch {batch} (.zip)", { batch: item.batch_id })}
                          onClick={() => void downloadBatch(item.batch_id)}
                        >
                          <Icon name="download" />
                        </button>
                      ) : null}
                      {onMarkDelete && !direct ? (
                        <button
                          type="button"
                          className="ds-aa-trash"
                          data-trash="batch"
                          data-target={item.batch_id}
                          disabled={!target.enabled}
                          aria-label={t("Пометить batch {batch} на удаление", { batch: item.batch_id })}
                          title={target.enabled ? t("Пометить batch {batch} на удаление", { batch: item.batch_id }) : t("Удалить можно только закрытый batch")}
                          onClick={() => onMarkDelete(target)}
                        >
                          <Icon name="trash" />
                        </button>
                      ) : null}
                    </span>
                  </div>
                  {collapsed ? null : item.dispatches.map((entry) => {
                    const on = filter.dispatch === entry.dispatch_id;
                    const shownHere = on || current === entry.dispatch_id;
                    const state = sessionStatus(entry);
                    const completed = !deleting && state === "other" && isCompletedDispatch(entry);
                    const label = deleting
                      ? stateText("deleting")
                      : completed
                        ? t("Выполнено")
                        : state === "other"
                          ? stateText(entry.state)
                          : t(STATUS_LABEL[state]);
                    const tone = deleting ? "err" : completed ? "ok" : STATUS_TONE[state] || "idle";
                    const source = runtimeSource(entry.runtime);
                    const made = commits[entry.dispatch_id] ?? entry.commits;
                    return (
                      <button
                        key={entry.dispatch_id}
                        type="button"
                        className={`ds-aa-row${shownHere ? " ds-on" : ""}`}
                        aria-pressed={on}
                        aria-current={shownHere ? "true" : undefined}
                        data-dispatch={entry.dispatch_id}
                        title={`${label} · ${entry.branch || entry.batch_id}`}
                        onClick={() => onChange({ ...filter, dispatch: on ? null : entry.dispatch_id })}
                      >
                        <span className={`ds-aa-st ds-aa-tone-${tone}`} data-state={entry.state}>
                          <Icon name={deleting ? "trash" : STATUS_ICON[state]} />
                          <span className="ds-sr">{label}</span>
                        </span>
                        <span className="ds-aa-badge">
                          <Icon name={roleIcon(dispatchRole(entry))} />
                        </span>
                        <span className="ds-aa-row-main">
                          <span className="ds-aa-row-top">
                            <b>{roleName(dispatchRole(entry))}</b>
                            {isFastImplement(entry) ? (
                              <span className="ds-aa-fast-badge" data-fast-implement-badge="true">
                                /fast-implement
                              </span>
                            ) : null}
                            <span className="ds-aa-id">{shortDispatch(entry.dispatch_id)}</span>
                          </span>
                          <span className="ds-aa-row-sub">
                            {entry.runtime ? <span data-runtime={entry.runtime}>{runtimeName(entry.runtime)}</span> : null}
                            {source ? <span>{t(source === "structured" ? "структура" : "лог")}</span> : null}
                            {made ? (
                              <span data-commits={made} title={t("Коммитов роли в ветке")}>
                                ⎇ {made}
                              </span>
                            ) : null}
                          </span>
                        </span>
                        <span className="ds-aa-row-end">
                          <span
                            className={`ds-aa-dur${entry.silent ? " ds-aa-silent" : ""}`}
                            title={t("{count} шагов", { count: stepCounts.get(entry.dispatch_id) ?? 0 })}
                          >
                            {isLive(entry) ? "" : `${t("шёл")} `}
                            {formatMinutes(ranMinutes(entry, now), language)}
                            {entry.silent ? ` · ${t("тишина")}` : ""}
                          </span>
                          <span className="ds-aa-at">{sessionMoment(entry)}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <div className="ds-aa-roster-foot">
        <div className="ds-aa-sources" role="group" aria-label={t("Источники шагов")}>
          <span data-source="structured" title={t("Шаги, роли и инструменты приходят структурированными.")}>
            <i className="ds-dot ds-dot-ok" />
            Claude Code, Antigravity: {t("структура")}
          </span>
          <span data-source="plain" title={t("Только хвост обычного лога: его строки не выдаются за шаги, рассуждения модели не показываются.")}>
            <i className="ds-dot" />
            Codex: {t("обычный лог")}
          </span>
        </div>
        <span>{t("Только наблюдаемые события; тишина не доказывает остановку.")}</span>
      </div>
    </section>
  );
}
