/* «Логи» tab inside Orchestration.tsx (ADR 0056): combines the compact «Сессия» timeline rail and
   key-event «События» nodes from AgentActivity inside two floating Bento islands. Single lazy
   `logs.subscribe` stream, pause/resume, ADR 0056 filters, ANSI-free plain copy, JSON `properties`
   / `exception` inspection, route-style stage_strip (explicit Known=false), Saga tree and clickable
   correlation_id navigation. No replay or .clef/.jsonl download buttons. */
import { Fragment, useEffect, useMemo, useState } from "react";
import { useI18n } from "../i18n";
import type { OrchestrationSnapshot } from "../ws/ledger";
import {
  EMPTY_LOG_FILTER,
  LOG_LEVELS,
  LOG_LEVEL_META,
  buildSagaTree,
  buildStageStrip,
  compactLogTime,
  entryRole,
  extractException,
  filterLogs,
  normalizeRoleKey,
  plainLogLine,
  stripAnsi,
} from "../ws/logs";
import type { LogEntryPayload, LogFilter, LogLevel, LogSource, StageStatus } from "../ws/logs";
import { useLiveLogs } from "./useLiveLogs";
import { Dot, Island, ScrollList } from "./ui";

const STAGE_GLYPHS: Readonly<Record<StageStatus, string>> = {
  ok: "✔",
  running: "▶",
  warn: "⚠",
  error: "✖",
  unknown: "○",
};

const QUICK_LEVELS: readonly (LogLevel | null)[] = [null, "Information", "Warning", "Error", "Debug"];

function isKeyLogEntry(entry: LogEntryPayload): boolean {
  return entry.level === "Warning" || entry.level === "Error" || entry.level === "Fatal";
}

function LivePulse() {
  return (
    <svg className="ds-orch-pulse-live" viewBox="0 0 19 13" fill="none" aria-hidden="true">
      <path
        d="M1 7h3.5l2-4.5 3 8 2.5-6 1.8 2.5H18"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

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

function countSecondaryFilters(filter: LogFilter): number {
  return [
    filter.sourceContext,
    filter.sagaId,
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
  const [copiedSeq, setCopiedSeq] = useState<number | null>(null);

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

  const filtered = useMemo(() => filterLogs(live.entries, filter), [live.entries, filter]);

  const levelCounts = useMemo(() => {
    const counts: Record<string, number> = { all: live.entries.length };
    for (const entry of live.entries) {
      counts[entry.level] = (counts[entry.level] ?? 0) + 1;
    }
    return counts;
  }, [live.entries]);

  const scope = useMemo(
    () => ({
      batchId: filter.batchId.trim() || null,
      sagaId: filter.sagaId.trim() || null,
    }),
    [filter.batchId, filter.sagaId],
  );
  const stageStrip = useMemo(() => buildStageStrip(live.entries, scope), [live.entries, scope]);
  const sagaTree = useMemo(
    () => buildSagaTree(live.entries, { batchId: scope.batchId }),
    [live.entries, scope.batchId],
  );

  const toggleExpanded = (seq: number) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(seq)) next.delete(seq);
      else next.add(seq);
      return next;
    });
  };

  const copyLine = (entry: LogEntryPayload) => {
    const text = plainLogLine(entry);
    void navigator.clipboard?.writeText(text).catch(() => undefined);
    setCopiedSeq(entry.seq);
  };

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
          title={t("Дерево Saga")}
          meta={<span className="ds-orch-mono ds-orch-faint">{sagaTree.length}</span>}
          id="orch-logs-saga-tree"
          className="ds-orch-compact ds-orch-saga-pane"
        >
          <div className="ds-orch-lfilters" id="orch-logs-filters">
            <div className="ds-orch-lchips" role="group" aria-label={t("Быстрый фильтр уровня")}>
              {QUICK_LEVELS.map((lvl) => {
                const active = filter.level === lvl;
                const label = lvl === null ? t("Все") : LOG_LEVEL_META[lvl].short;
                const count = lvl === null ? levelCounts.all : (levelCounts[lvl] ?? 0);
                return (
                  <button
                    key={lvl ?? "all"}
                    type="button"
                    className={`ds-orch-lchip${active ? " ds-on" : ""}`}
                    aria-pressed={active}
                    onClick={() => setFilter((current) => ({ ...current, level: active && lvl !== null ? null : lvl }))}
                  >
                    <span>{label}</span>
                    <em>{count}</em>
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
                    {id}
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

            <details className="ds-orch-lmore" open={secondaryCount > 0}>
              <summary className="ds-orch-lmore-sum">
                <span>{t("Фильтры полей и уровней")}</span>
                {secondaryCount > 0 && <span className="ds-orch-pill ds-orch-pill-sm">{secondaryCount}</span>}
              </summary>
              <div className="ds-orch-lmore-grid">
                <select
                  className="ds-select ds-orch-lselect"
                  aria-label={t("Уровень")}
                  id="orch-logs-level"
                  value={filter.level ?? ""}
                  onChange={(event) =>
                    setFilter((current) => ({ ...current, level: (event.target.value || null) as LogLevel | null }))
                  }
                >
                  <option value="">{t("Все уровни")}</option>
                  {LOG_LEVELS.map((level) => (
                    <option key={level} value={level}>
                      {`${LOG_LEVEL_META[level].glyph} ${level}`}
                    </option>
                  ))}
                </select>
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
                    onClick={() =>
                      setFilter((current) => ({ ...current, sagaId: active ? "" : node.sagaId }))
                    }
                  >
                    <span className="ds-orch-saga-dot" data-status={node.status} aria-hidden="true">
                      {STAGE_GLYPHS[node.status]}
                    </span>
                    <span className="ds-orch-saga-body">
                      <span className="ds-orch-saga-head">
                        <span className="ds-orch-mono ds-orch-clip">{node.sagaId}</span>
                        <span className="ds-orch-mono ds-orch-faint">{node.count}</span>
                      </span>
                      {node.steps.length > 0 && (
                        <span className="ds-orch-saga-steps ds-orch-mono ds-orch-faint">
                          {node.steps.join(" → ")}
                        </span>
                      )}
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
          title={filter.sagaId.trim() || t("Поток событий")}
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
                <span key={`${chip.label}:${chip.value}`} className="ds-orch-filter-chip">
                  <span>{`${chip.label}=${chip.value}`}</span>
                  <button type="button" aria-label={t("Убрать фильтр {label}", { label: chip.label })} onClick={chip.clear}>
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* Route bar styled after AgentActivity Session route (orange pulse + chevrons) */}
          <section
            className="ds-orch-stage-strip"
            id="orch-logs-stage-strip"
            data-known={stageStrip.known ? "true" : "false"}
            aria-label={t("Полоса этапов")}
          >
            {stageStrip.known ? (
              <div className="ds-orch-route">
                {stageStrip.stages.map((item, idx) => (
                  <Fragment key={item.stage}>
                    <span className="ds-orch-rnode" data-status={item.status}>
                      {item.status === "running" ? (
                        <LivePulse />
                      ) : (
                        <span className="ds-orch-rcore" data-status={item.status} aria-hidden="true" />
                      )}
                      <span>{item.stage}</span>
                      <span className="ds-orch-mono ds-orch-faint">{item.count}</span>
                    </span>
                    {idx < stageStrip.stages.length - 1 && (
                      <span
                        className={`ds-orch-rchevs${item.status === "ok" ? " ds-orch-rchevs-done" : item.status === "running" ? " ds-orch-rchevs-live" : ""}`}
                        aria-hidden="true"
                      >
                        <i>›</i>
                        <i>›</i>
                        <i>›</i>
                      </span>
                    )}
                  </Fragment>
                ))}
              </div>
            ) : (
              <span className="ds-orch-stage-unknown" data-known="false">
                <span aria-hidden="true">○</span>
                <span>{t("Неизвестно (Known=false): событий этапов для выбранного batch/Saga нет.")}</span>
              </span>
            )}
          </section>

          {/* Hybrid rail: Key events (Warning/Error/Fatal) as «События» ringed nodes; routine events as compact «Сессия» indented steps */}
          <ScrollList label={t("Список логов")} id="orch-logs-list" className="ds-orch-log-rail">
            {filtered.length === 0 ? (
              <p className="ds-empty">
                {live.entries.length ? t("Нет записей по выбранным фильтрам.") : t("Ожидание событий лога.")}
              </p>
            ) : (
              filtered.map((entry) => {
                const meta = LOG_LEVEL_META[entry.level];
                const role = entryRole(entry);
                const roleKey = normalizeRoleKey(role);
                const isOpen = expanded.has(entry.seq);
                const exception = extractException(entry);
                const hasDetails = Object.keys(entry.properties).length > 0 || exception !== null;
                const keyEvent = isKeyLogEntry(entry);
                return (
                  <article
                    key={entry.seq}
                    className={`ds-orch-log-row${keyEvent ? " ds-orch-log-key" : " ds-orch-log-sub"}${meta.bold ? " ds-orch-log-bold" : ""}`}
                    data-seq={entry.seq}
                    data-level={entry.level}
                    data-key={keyEvent ? "true" : "false"}
                  >
                    {keyEvent ? (
                      <span className="ds-orch-vnode" data-tone={meta.tone} aria-hidden="true">
                        {meta.glyph}
                      </span>
                    ) : (
                      <span className="ds-orch-pin" data-tone={meta.tone} aria-hidden="true" />
                    )}

                    <div className="ds-orch-log-content">
                      <div className="ds-orch-log-main">
                        <span className="ds-orch-log-time ds-orch-mono ds-orch-faint">
                          {compactLogTime(entry.timestamp)}
                        </span>
                        <span
                          className="ds-orch-log-lvl ds-orch-mono"
                          data-tone={meta.tone}
                          data-bold={meta.bold ? "true" : "false"}
                        >
                          <span aria-hidden="true">{meta.glyph}</span> {meta.short}
                        </span>
                        {role && (
                          <span className="ds-orch-log-role ds-orch-mono" data-role={roleKey ?? "unknown"}>
                            {role}
                          </span>
                        )}
                        <span className="ds-orch-log-src ds-orch-mono ds-orch-faint">
                          {stripAnsi(entry.source_context || entry.source)}
                        </span>
                        <span className="ds-orch-log-msg">{stripAnsi(entry.message)}</span>
                        <span className="ds-orch-log-row-actions">
                          {entry.correlation_id && (
                            <button
                              type="button"
                              className="ds-orch-linkbtn ds-orch-mono ds-orch-small"
                              data-correlation-id={entry.correlation_id}
                              title={t("Фильтр по correlation_id")}
                              onClick={() =>
                                setFilter((current) => ({
                                  ...current,
                                  correlationId: entry.correlation_id ?? "",
                                }))
                              }
                            >
                              {`corr=${entry.correlation_id}`}
                            </button>
                          )}
                          <button
                            type="button"
                            className="ds-orch-linkbtn ds-orch-small"
                            aria-label={t("Копировать строку")}
                            onClick={() => copyLine(entry)}
                          >
                            {copiedSeq === entry.seq ? t("Скопировано") : t("Копия")}
                          </button>
                          {hasDetails && (
                            <button
                              type="button"
                              className="ds-orch-linkbtn ds-orch-small"
                              aria-expanded={isOpen}
                              onClick={() => toggleExpanded(entry.seq)}
                            >
                              {isOpen ? t("Скрыть") : "JSON"}
                            </button>
                          )}
                        </span>
                      </div>
                      {isOpen && (
                        <div className="ds-orch-log-detail">
                          {Object.keys(entry.properties).length > 0 && (
                            <pre className="ds-orch-log-pre ds-orch-mono">
                              {JSON.stringify(entry.properties, null, 2)}
                            </pre>
                          )}
                          {exception && (
                            <pre className="ds-orch-log-pre ds-orch-log-exc ds-orch-mono">
                              {exception}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  </article>
                );
              })
            )}
          </ScrollList>

          <div className="ds-orch-live-foot">
            <span className="ds-orch-live-l">
              {live.paused ? <Dot tone="warn" /> : <LivePulse />}
              <span>{live.paused ? t("Поток на паузе — новые события буферизуются") : t("Живой поток событий (logs.subscribe)")}</span>
            </span>
            <span className="ds-orch-mono ds-orch-faint">{runtimeLabel}</span>
          </div>
        </Island>
      </div>
    </div>
  );
}
