/* «Логи» tab inside Orchestration.tsx (ADR 0056): the filters and the Saga tree on the left, the
   compact «Сессия» rail with the key-event «События» nodes of AgentActivity on the right. Single lazy
   `logs.subscribe` stream, pause/resume, ADR 0056 filters, ANSI-free plain copy, JSON `properties`
   / `exception` inspection, a stage strip of the selected Saga or batch (explicit Known=false) and
   clickable correlation_id navigation. The list follows new events until the reader scrolls up.
   No replay or .clef/.jsonl download buttons. */
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useI18n } from "../i18n";
import type { OrchestrationSnapshot } from "../ws/ledger";
import {
  EMPTY_LOG_FILTER,
  LOG_LEVEL_META,
  attributeBatches,
  buildSagaTree,
  buildStageStrip,
  compactLogTime,
  countAtLeast,
  filterLogs,
  orderLogs,
  shortId,
} from "../ws/logs";
import type { LogFilter, LogLevel, LogSource, StageStatus } from "../ws/logs";
import { LogRow } from "./LogRow";
import { useLiveLogs } from "./useLiveLogs";
import { Dot, Island, Pulse, ScrollList } from "./ui";

const STAGE_GLYPHS: Readonly<Record<StageStatus, string>> = {
  ok: "✔",
  running: "▶",
  warn: "⚠",
  error: "✖",
  unknown: "○",
};
const STATUS_LABELS: Readonly<Record<StageStatus, string>> = {
  ok: "завершён",
  running: "выполняется",
  warn: "предупреждение",
  error: "ошибка",
  unknown: "неизвестно",
};

/** The level filter keeps the chosen level and every more severe one, as the TUI and the server do.
    «Все» stands for the lowest levels: Debug and above is nearly every entry. */
const QUICK_LEVELS: readonly LogLevel[] = ["Information", "Warning", "Error"];
/** Pixels from the end at which the list still counts as scrolled to its newest entry. */
const FOLLOW_SLACK = 24;

const atEnd = (list: HTMLElement) => list.scrollHeight - list.scrollTop - list.clientHeight <= FOLLOW_SLACK;

export interface LogsTabProps {
  data: OrchestrationSnapshot;
  batch: string;
  onBatch: (batchId: string) => void;
  initialFilter?: Partial<Pick<LogFilter, "correlationId" | "dispatchId" | "sagaId" | "ticket">>;
}

function hasActiveFilter(filter: LogFilter): boolean {
  return Boolean(
    filter.level ||
      filter.source ||
      filter.sourceContext.trim() ||
      filter.sagaId.trim() ||
      filter.epicId.trim() ||
      filter.batchId.trim() ||
      filter.dispatchId.trim() ||
      filter.ticket.trim() ||
      filter.correlationId.trim() ||
      filter.search.trim(),
  );
}

/** The field filters set inside the folded block; the Saga is chosen in the tree. */
function countSecondaryFilters(filter: LogFilter): number {
  return [
    filter.sourceContext,
    filter.epicId,
    filter.dispatchId,
    filter.ticket,
    filter.correlationId,
  ].filter((v) => v.trim().length > 0).length;
}

export function LogsTab({ data, batch, onBatch, initialFilter }: LogsTabProps) {
  const { t } = useI18n();
  const live = useLiveLogs();
  const [filter, setFilter] = useState<LogFilter>(() => ({
    ...EMPTY_LOG_FILTER,
    batchId: batch,
    correlationId: initialFilter?.correlationId ?? "",
    dispatchId: initialFilter?.dispatchId ?? "",
    sagaId: initialFilter?.sagaId ?? "",
    ticket: initialFilter?.ticket ?? "",
  }));
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => new Set());
  const [following, setFollowing] = useState(true);
  const list = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setFilter((current) => (current.batchId === batch ? current : { ...current, batchId: batch }));
  }, [batch]);

  useEffect(() => {
    if (!initialFilter) return;
    setFilter((current) => ({
      ...current,
      ...(initialFilter.correlationId !== undefined ? { correlationId: initialFilter.correlationId } : {}),
      ...(initialFilter.dispatchId !== undefined ? { dispatchId: initialFilter.dispatchId } : {}),
      ...(initialFilter.sagaId !== undefined ? { sagaId: initialFilter.sagaId } : {}),
      ...(initialFilter.ticket !== undefined ? { ticket: initialFilter.ticket } : {}),
    }));
  }, [initialFilter?.correlationId, initialFilter?.dispatchId, initialFilter?.sagaId, initialFilter?.ticket]);

  const batchOptions = useMemo(() => {
    const ids = new Set<string>();
    for (const item of data.ledger.batches) ids.add(item.batch_id);
    for (const item of data.history.batches) ids.add(item.batch_id);
    if (batch) ids.add(batch);
    return [...ids];
  }, [data.ledger.batches, data.history.batches, batch]);

  const entries = useMemo(
    () => orderLogs(attributeBatches(live.entries, data.ledger.stages)),
    [live.entries, data.ledger.stages],
  );
  const filtered = useMemo(() => filterLogs(entries, filter), [entries, filter]);
  // A chip counts the rows it would leave under the other filters.
  const anyLevel = useMemo(() => filterLogs(entries, { ...filter, level: null }), [entries, filter]);

  const scope = useMemo(
    () => ({
      batchId: filter.batchId.trim() || null,
      sagaId: filter.sagaId.trim() || null,
    }),
    [filter.batchId, filter.sagaId],
  );
  const scoped = scope.batchId !== null || scope.sagaId !== null;
  const stageStrip = useMemo(() => buildStageStrip(entries, scope), [entries, scope]);
  const sagaTree = useMemo(() => buildSagaTree(entries, { batchId: scope.batchId }), [entries, scope.batchId]);

  // A new filter shows another list: it starts at its newest entry again.
  useEffect(() => setFollowing(true), [filter]);
  useLayoutEffect(() => {
    if (following && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [filtered, following]);
  // Unfolded details push the newest entry away: stay with what the reader opened.
  useLayoutEffect(() => {
    if (list.current) setFollowing(atEnd(list.current));
  }, [expanded]);

  const filterByCorrelation = useCallback(
    (correlationId: string) => setFilter((current) => ({ ...current, correlationId })),
    [],
  );
  const toggleExpanded = useCallback((seq: number) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(seq)) next.delete(seq);
      else next.add(seq);
      return next;
    });
  }, []);

  const clearFilters = () => {
    onBatch("");
    setFilter({ ...EMPTY_LOG_FILTER });
  };

  const updateBatch = (nextBatch: string) => {
    onBatch(nextBatch);
    setFilter((current) => ({ ...current, batchId: nextBatch }));
  };

  const runtimeLabel =
    live.runtimeSource === "unavailable"
      ? t("runtime недоступен{reason}", {
          reason: live.runtimeReason ? `: ${live.runtimeReason}` : "",
        })
      : live.runtimeSource === "available"
        ? t("runtime подключён")
        : t("подключение к потоку");

  const secondaryCount = countSecondaryFilters(filter);
  const activeChips: { label: string; value: string; clear: () => void }[] = [];
  if (filter.batchId.trim()) activeChips.push({ label: "batch", value: filter.batchId.trim(), clear: () => updateBatch("") });
  if (filter.sagaId.trim()) activeChips.push({ label: "saga", value: filter.sagaId.trim(), clear: () => setFilter((c) => ({ ...c, sagaId: "" })) });
  if (filter.correlationId.trim()) activeChips.push({ label: "corr", value: filter.correlationId.trim(), clear: () => setFilter((c) => ({ ...c, correlationId: "" })) });
  if (filter.dispatchId.trim()) activeChips.push({ label: "dispatch", value: filter.dispatchId.trim(), clear: () => setFilter((c) => ({ ...c, dispatchId: "" })) });
  if (filter.ticket.trim()) activeChips.push({ label: "ticket", value: filter.ticket.trim(), clear: () => setFilter((c) => ({ ...c, ticket: "" })) });
  if (filter.epicId.trim()) activeChips.push({ label: "epic", value: filter.epicId.trim(), clear: () => setFilter((c) => ({ ...c, epicId: "" })) });
  if (filter.sourceContext.trim()) activeChips.push({ label: "ctx", value: filter.sourceContext.trim(), clear: () => setFilter((c) => ({ ...c, sourceContext: "" })) });

  return (
    <div className="ds-orch-logs" id="orch-logs-panel">
      {live.error && (
        <div className="ds-alert ds-alert-err" role="alert" id="orch-logs-error" data-code={live.error}>
          <b>{t("Поток логов недоступен: {code}", { code: live.error })}</b>
        </div>
      )}

      <div className="ds-orch-logs-grid">
        {/* Left floating island: filters + Saga roster (modeled after AgentActivity Sessions island) */}
        <Island
          title={t("Фильтры")}
          id="orch-logs-saga-tree"
          className="ds-orch-compact ds-orch-saga-pane"
        >
          <div className="ds-orch-lfilters" id="orch-logs-filters">
            <div className="ds-orch-lchips" role="group" aria-label={t("Быстрый фильтр уровня")}>
              {[null, ...QUICK_LEVELS].map((lvl) => {
                const active = filter.level === lvl;
                return (
                  <button
                    key={lvl ?? "all"}
                    type="button"
                    className={`ds-orch-lchip${active ? " ds-on" : ""}`}
                    aria-pressed={active}
                    title={lvl === null ? undefined : t("{level} и важнее", { level: lvl })}
                    onClick={() => setFilter((current) => ({ ...current, level: active ? null : lvl }))}
                  >
                    <span>{lvl === null ? t("Все") : `${LOG_LEVEL_META[lvl].short}+`}</span>
                    <em>{lvl === null ? anyLevel.length : countAtLeast(anyLevel, lvl)}</em>
                  </button>
                );
              })}
            </div>

            <div className="ds-orch-lselects">
              <select
                className="ds-select ds-orch-lselect"
                aria-label={t("Batch")}
                id="orch-logs-batch"
                value={filter.batchId}
                onChange={(event) => updateBatch(event.target.value)}
              >
                <option value="">{t("Все batch")}</option>
                {batchOptions.map((id) => (
                  <option key={id} value={id}>
                    {shortId(id)}
                  </option>
                ))}
              </select>
              <select
                className="ds-select ds-orch-lselect"
                aria-label={t("Источник")}
                id="orch-logs-source"
                value={filter.source ?? ""}
                onChange={(event) =>
                  setFilter((current) => ({ ...current, source: (event.target.value || null) as LogSource | null }))
                }
              >
                <option value="">{t("Все источники")}</option>
                <option value="console">console</option>
                <option value="runtime">runtime</option>
              </select>
            </div>

            <input
              type="search"
              className="ds-input ds-orch-lsearch"
              aria-label={t("Поиск по логам")}
              id="orch-logs-search"
              placeholder={t("Поиск по сообщению и properties")}
              value={filter.search}
              onChange={(event) => setFilter((current) => ({ ...current, search: event.target.value }))}
            />

            <details className="ds-orch-lmore" id="orch-logs-fields">
              <summary className="ds-orch-lmore-sum">
                <span>{t("Фильтры полей")}</span>
                {secondaryCount > 0 && <span className="ds-orch-pill ds-orch-pill-sm">{secondaryCount}</span>}
              </summary>
              <div className="ds-orch-lmore-grid">
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="source_context"
                  placeholder="source_context"
                  value={filter.sourceContext}
                  onChange={(event) => setFilter((current) => ({ ...current, sourceContext: event.target.value }))}
                />
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="saga_id"
                  placeholder="saga_id"
                  value={filter.sagaId}
                  onChange={(event) => setFilter((current) => ({ ...current, sagaId: event.target.value }))}
                />
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="epic_id"
                  placeholder="epic_id"
                  value={filter.epicId}
                  onChange={(event) => setFilter((current) => ({ ...current, epicId: event.target.value }))}
                />
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="dispatch_id"
                  placeholder="dispatch_id"
                  value={filter.dispatchId}
                  onChange={(event) => setFilter((current) => ({ ...current, dispatchId: event.target.value }))}
                />
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="ticket"
                  placeholder="ticket"
                  value={filter.ticket}
                  onChange={(event) => setFilter((current) => ({ ...current, ticket: event.target.value }))}
                />
                <input
                  type="text"
                  className="ds-input ds-orch-linput"
                  aria-label="correlation_id"
                  placeholder="correlation_id"
                  value={filter.correlationId}
                  onChange={(event) => setFilter((current) => ({ ...current, correlationId: event.target.value }))}
                />
              </div>
            </details>
          </div>

          <div className="ds-orch-saga-title">
            <h3 className="ds-orch-label">{t("Дерево Saga")}</h3>
            <span className="ds-orch-mono ds-orch-faint">{sagaTree.length}</span>
          </div>
          <ScrollList label={t("Дерево Saga")} id="orch-logs-saga-list" className="ds-orch-saga-list">
            {sagaTree.length === 0 ? (
              <p className="ds-empty">{t("Событий Saga в буфере нет.")}</p>
            ) : (
              sagaTree.map((node) => {
                const active = filter.sagaId === node.sagaId;
                return (
                  <button
                    key={node.sagaId}
                    type="button"
                    className={`ds-orch-saga-node${active ? " ds-orch-on" : ""}`}
                    aria-pressed={active}
                    data-saga={node.sagaId}
                    data-status={node.status}
                    title={`${node.sagaId}\n${t(STATUS_LABELS[node.status])}`}
                    onClick={() =>
                      setFilter((current) => ({ ...current, sagaId: active ? "" : node.sagaId }))
                    }
                  >
                    <span className="ds-orch-saga-dot" data-status={node.status} role="img" aria-label={t(STATUS_LABELS[node.status])}>
                      {STAGE_GLYPHS[node.status]}
                    </span>
                    <span className="ds-orch-saga-body">
                      <span className="ds-orch-saga-head">
                        <span className="ds-orch-mono ds-orch-clip">{shortId(node.sagaId)}</span>
                        <span className="ds-orch-mono ds-orch-faint">
                          {node.lastTimestamp ? compactLogTime(node.lastTimestamp) : ""}
                        </span>
                      </span>
                      <span className="ds-orch-saga-steps ds-orch-mono ds-orch-faint">
                        {[node.contour, node.steps.map(shortId).join(" → ")].filter(Boolean).join(" · ")}
                      </span>
                    </span>
                  </button>
                );
              })
            )}
          </ScrollList>

          <div
            className="ds-orch-logs-status"
            id="orch-logs-status"
            data-paused={live.paused ? "true" : "false"}
          >
            <span className="ds-orch-logs-state">
              <Dot tone={live.error ? "err" : live.paused ? "warn" : live.subscribed ? "ok" : "idle"} />
              <b>{live.paused ? t("Пауза") : "Live"}</b>
              <span className="ds-orch-mono ds-orch-faint">{runtimeLabel}</span>
            </span>
            <span className="ds-orch-logs-state">
              <span className="ds-orch-mono ds-orch-faint">
                {t("{shown} из {total}", { shown: filtered.length, total: live.entries.length })}
              </span>
              {live.dropped > 0 && (
                <span className="ds-orch-pill ds-orch-pill-sm" data-dropped={live.dropped}>
                  {t("пропущено: {count}", { count: live.dropped })}
                </span>
              )}
            </span>
          </div>
        </Island>

        {/* Right floating island: route stage strip + hybrid Session/Events timeline rail */}
        <Island
          title={
            scope.sagaId ? (
              <span title={scope.sagaId}>{`Saga ${shortId(scope.sagaId)}`}</span>
            ) : (
              t("Поток событий")
            )
          }
          meta={
            <span className="ds-orch-logs-actions">
              <span className="ds-orch-mono ds-orch-faint">{filtered.length}</span>
              <button
                type="button"
                id="orch-logs-pause"
                className="ds-btn ds-btn-sm"
                onClick={() => (live.paused ? live.resume() : live.pause())}
              >
                {live.paused ? t("Возобновить") : t("Пауза")}
              </button>
              {hasActiveFilter(filter) && (
                <button
                  type="button"
                  id="orch-logs-clear-filters"
                  className="ds-btn ds-btn-sm"
                  onClick={clearFilters}
                >
                  {t("Сбросить фильтры")}
                </button>
              )}
            </span>
          }
          id="orch-logs-stream"
          className="ds-orch-compact ds-orch-stream-pane"
        >
          {activeChips.length > 0 && (
            <div className="ds-orch-active-chips">
              {activeChips.map((chip) => (
                <span key={`${chip.label}:${chip.value}`} className="ds-orch-filter-chip" title={chip.value}>
                  <span className="ds-orch-clip">{`${chip.label}=${shortId(chip.value)}`}</span>
                  <button type="button" aria-label={t("Убрать фильтр {label}", { label: chip.label })} onClick={chip.clear}>
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* Route bar styled after AgentActivity Session route (orange pulse + chevrons). Steps of
              unrelated Sagas make no route, so the strip needs a Saga or a batch. */}
          <section
            className="ds-orch-stage-strip"
            id="orch-logs-stage-strip"
            data-known={scoped && stageStrip.known ? "true" : "false"}
            data-scroll="list"
            tabIndex={0}
            aria-label={t("Полоса этапов")}
          >
            {!scoped ? (
              <span className="ds-orch-stage-unknown">{t("Выберите Saga или batch, чтобы увидеть этапы.")}</span>
            ) : stageStrip.known ? (
              stageStrip.stages.map((item, idx) => (
                <Fragment key={item.stage}>
                  {idx > 0 && (
                    <span className="ds-orch-rchevs" aria-hidden="true">
                      ›
                    </span>
                  )}
                  <span
                    className="ds-orch-rnode"
                    data-stage={item.stage}
                    data-status={item.status}
                    title={`${item.stage}: ${t(STATUS_LABELS[item.status])}`}
                  >
                    {item.status === "running" ? (
                      <Pulse />
                    ) : (
                      <span className="ds-orch-rglyph" aria-hidden="true">
                        {STAGE_GLYPHS[item.status]}
                      </span>
                    )}
                    <span>{shortId(item.stage)}</span>
                    <span className="ds-sr">{t(STATUS_LABELS[item.status])}</span>
                  </span>
                </Fragment>
              ))
            ) : (
              <span className="ds-orch-stage-unknown" data-known="false">
                <span aria-hidden="true">○</span>
                <span>{t("Неизвестно (Known=false): событий этапов для выбранного batch/Saga нет.")}</span>
              </span>
            )}
          </section>

          {live.paused && (
            <p className="ds-orch-note" id="orch-logs-paused">
              {t("Поток на паузе — новые события буферизуются")}
            </p>
          )}

          {/* Hybrid rail: Key events (Warning/Error/Fatal) as «События» ringed nodes; routine events as compact «Сессия» indented steps */}
          <div className="ds-orch-log-wrap">
            <ScrollList
              label={t("Список логов")}
              id="orch-logs-list"
              className="ds-orch-log-rail"
              ref={list}
              onScroll={(event) => setFollowing(atEnd(event.currentTarget))}
            >
              {filtered.length === 0 ? (
                <p className="ds-empty">
                  {live.entries.length ? t("Нет записей по выбранным фильтрам.") : t("Ожидание событий лога.")}
                </p>
              ) : (
                filtered.map((entry) => (
                  <LogRow
                    key={entry.seq}
                    entry={entry}
                    open={expanded.has(entry.seq)}
                    onToggle={toggleExpanded}
                    onCorrelation={filterByCorrelation}
                  />
                ))
              )}
            </ScrollList>
            {!following && (
              <button type="button" id="orch-logs-follow" className="ds-btn ds-btn-sm ds-orch-log-follow" onClick={() => setFollowing(true)}>
                {t("К новым событиям")} <span aria-hidden="true">↓</span>
              </button>
            )}
          </div>
        </Island>
      </div>
    </div>
  );
}
