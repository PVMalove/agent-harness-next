/* «Runtime» of the v4 Orchestration mockup: the runtime KPI strip, the stage states with the age of
   open stages against the role p50 and the ledger lock (worded as the TUI's `lock_text`), and the
   batch history of `batch list` with the coordinator's role progress and the state filter. */
import { useState } from "react";
import { useI18n } from "../i18n";
import { roleName } from "../steps/ActivityViews";
import type { OrchestrationSnapshot } from "../ws/ledger";
import { ALL_STATES, STATE_LABELS, batchesInState, lockLines, lockState, seconds, stateFilterItems } from "./format";
import { ACTIVE, attemptsText, countsOf, numberOf, segClass, sum } from "./model";
import type { DotTone } from "./model";
import { Dot, Island, KpiStrip, KvGrid, Pill, Pulse, ScrollList } from "./ui";

const LOCK_TONE = { ok: "ok", warn: "warn", fail: "err" } as const;
const HISTORY_TONE = (state: string): DotTone =>
  state === "active" ? "ok" : state === "blocked" || state === "failed" ? "err" : state === "abandoned" ? "err" : state === "awaiting-approval" ? "warn" : "idle";

export function RuntimeTab({ data, onOpen }: { data: OrchestrationSnapshot; onOpen: (tab: "containers" | "gates") => void }) {
  const { t, language, state: stateText } = useI18n();
  const [filter, setFilter] = useState(ALL_STATES);
  const runtime = data.analytics.runtime;
  const stageStates = countsOf(runtime.stage_states);
  const stageTotal = sum(stageStates);
  const openAge = countsOf(runtime.open_age_by_role);
  const p50 = countsOf(data.analytics.flow.stage_p50_by_role);
  const open = data.ledger.stages.filter((stage) => ACTIVE.has(stage.state)).sort((a, b) => ((a.started_at || a.at) < (b.started_at || b.at) ? -1 : 1));
  const oldest = open[0];
  const lock = data.lock;
  const lockTone = LOCK_TONE[lockState(lock.lock)];
  const lines = lockLines(lock.lock, lock.error, language);
  const verdict = lock.lock && typeof lock.lock.verdict === "string" ? lock.lock.verdict : lock.lock?.locked ? "—" : t("свободен");
  const scale = Math.max(1, ...Object.entries(openAge).map(([role, age]) => Math.max(age, p50[role] ?? 0)));
  const history = data.history;
  const shown = batchesInState(history, filter);
  const dispatches = history.batches.reduce((total, batch) => total + batch.dispatches, 0);
  const openDispatches = history.batches.reduce((total, batch) => total + batch.open_dispatches, 0);
  const completed = history.batches.filter((batch) => batch.state === "completed").length;
  const cancelled = history.batches.filter((batch) => batch.state === "abandoned" || batch.state === "failed").length;
  const containers = data.containers?.containers.length;
  const ticketsOf = (role: string) => [...new Set(open.filter((stage) => stage.role === role).map((stage) => stage.ticket || stage.batch_id))].join(", ");
  const filterLabel = (key: string, label: string) => {
    const count = /\((\d+)\)$/.exec(label)?.[1] ?? "0";
    return `${t(key === ALL_STATES ? "все" : (STATE_LABELS[key] ?? key))} (${count})`;
  };
  return (
    <>
      <KpiStrip
        id="orch-runtime-kpis"
        label={t("Сводка runtime")}
        cards={[
          { label: t("Не завершено"), mark: (numberOf(runtime.unfinished) ?? 0) > 0 ? <Pulse /> : <Dot tone="idle" />, value: numberOf(runtime.unfinished) ?? "—", sub: t("из {count} dispatch", { count: data.ledger.stages.length }) },
          {
            label: t("Старейшая открытая"),
            mark: <Dot tone={oldest ? "warn" : "idle"} />,
            value: seconds(runtime.oldest_unfinished_seconds, language),
            sub: oldest ? `${roleName(oldest.role)} (${oldest.ticket || oldest.batch_id})` : "—",
          },
          { label: t("Устаревшие dispatch"), mark: <Dot tone={(numberOf(runtime.stale_dispatches) ?? 0) > 0 ? "warn" : "ok"} />, value: numberOf(runtime.stale_dispatches) ?? "—", sub: t("без движения: {count}", { count: numberOf(runtime.stale) ?? 0 }) },
          { label: t("Heartbeat p95"), mark: <span className="ds-orch-mono ds-orch-faint">lease</span>, value: seconds(runtime.heartbeat_age_p95_seconds, language), sub: `lock: ${verdict}` },
        ]}
      />
      <div className="ds-orch-even">
        <Island title={t("Состояния стадий, возраст и Lock")} meta={<span className="ds-orch-mono">{t("{count} dispatch · ledger", { count: stageTotal })}</span>} id="orch-runtime-stages">
          <div className="ds-orch-block">
            <div className="ds-orch-row-between">
              <span className="ds-orch-label">{t("Состояния стадий (stage_states)")}</span>
              <span className="ds-orch-mono ds-orch-faint ds-orch-small">{Object.entries(stageStates).map(([key, value]) => `${stateText(key)} ${value}`).join(" · ") || "—"}</span>
            </div>
            <div className="ds-orch-stack" aria-hidden="true">
              {stageTotal > 0 &&
                Object.entries(stageStates).map(([key, value]) => (
                  <span key={key} className={ACTIVE.has(key) ? "ds-orch-fill-live" : key === "reported" ? "ds-orch-fill-ok" : key === "failed" || key === "blocked" ? "ds-orch-fill-err" : "ds-orch-fill-idle"} style={{ width: `${(value / stageTotal) * 100}%` }} title={`${stateText(key)}: ${value}`} />
                ))}
            </div>
            <div className="ds-orch-legend ds-orch-legend-wide">
              {Object.entries(stageStates).map(([key, value]) => (
                <span key={key}>
                  <Dot tone={ACTIVE.has(key) ? "live" : key === "reported" ? "ok" : key === "failed" || key === "blocked" ? "err" : "idle"} />
                  {stateText(key)} <b>{value}</b>
                </span>
              ))}
              <span className="ds-orch-push">
                Stale dispatch: <b>{numberOf(runtime.stale_dispatches) ?? 0}</b>
              </span>
            </div>
          </div>
          <div className="ds-orch-block ds-orch-rule">
            <div className="ds-orch-row-between">
              <span className="ds-orch-label">{t("Возраст открытых этапов vs p50")}</span>
            </div>
            <div className="ds-orch-bullets" id="orch-open-age">
              {Object.keys(openAge).length === 0 ? (
                <p className="ds-orch-note">{t("Открытых этапов нет")}</p>
              ) : (
                Object.entries(openAge).map(([role, age]) => {
                  const norm = p50[role];
                  const over = norm === undefined || age > norm;
                  const tickets = ticketsOf(role);
                  return (
                    <div className="ds-orch-bullet" key={role} data-role={role}>
                      <div className="ds-orch-bullet-head">
                        <b>{tickets ? `${roleName(role)} (${tickets})` : roleName(role)}</b>
                        <span className="ds-orch-mono" data-tone={over ? "warn" : "ok"}>
                          {seconds(age, language)} <span className="ds-orch-faint">· {norm === undefined ? t("p50 нет данных") : `p50 ${seconds(norm, language)}`}</span>
                        </span>
                      </div>
                      <div className="ds-orch-track">
                        <span className={over ? "ds-orch-track-wait" : "ds-orch-track-stage"} style={{ left: 0, width: `${(age / scale) * 100}%` }} />
                        {norm !== undefined && <span className="ds-orch-track-mark" style={{ left: `${(norm / scale) * 100}%` }} />}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
          <div className={`ds-orch-lock ds-orch-lock-${lockTone}`} id="ledger-lock">
            <b>
              <Dot tone={lockTone} />
              {lines[0]}
            </b>
            {lines.slice(1).map((line, index) => (
              <span key={index}>{line}</span>
            ))}
          </div>
          <div className="ds-orch-row-between">
            <span className="ds-orch-faint ds-orch-small">{t("Operations и Recovery checks в снимке не собираются.")}</span>
            <button type="button" className="ds-btn ds-btn-sm" id="open-recovery" onClick={() => onOpen("gates")}>
              {t("Открыть Recovery")} →
            </button>
          </div>
        </Island>

        <Island
          title={t("История batch ({count} из {total})", { count: shown.length, total: history.batches.length })}
          meta={
            <select id="state-filter" className="ds-select ds-orch-select" aria-label={t("Фильтр по состоянию")} value={filter} onChange={(event) => setFilter(event.target.value)}>
              {stateFilterItems(history).map(([key, label]) => (
                <option key={key} value={key}>
                  {filterLabel(key, label)}
                </option>
              ))}
            </select>
          }
          id="batch-history"
        >
          {history.unavailable && <p className="ds-alert ds-alert-err">{history.unavailable}</p>}
          <ScrollList label={t("История batch")} className="ds-orch-grow">
            {shown.length === 0 ? (
              <p className="ds-empty">{t("Ничего не найдено")}</p>
            ) : (
              <table className="ds-orch-table ds-orch-table-compact ds-orch-table-fixed">
                <colgroup>
                  <col className="ds-orch-col-batch-wide" />
                  <col className="ds-orch-col-status" />
                  <col className="ds-orch-col-progress" />
                  <col className="ds-orch-col-dispatch" />
                  <col />
                </colgroup>
                <thead>
                  <tr>
                    <th scope="col">Batch</th>
                    <th scope="col">{t("Статус")}</th>
                    <th scope="col">{t("Прогресс ролей")}</th>
                    <th scope="col">Dispatch</th>
                    <th scope="col">{t("След. шаг")}</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((batch) => (
                    <tr key={batch.batch_id} data-batch={batch.batch_id}>
                      <td className="ds-orch-strong ds-orch-mono ds-orch-nowrap" title={batch.batch_id}>
                        {batch.ticket || "—"} <span className="ds-orch-faint">{batch.batch_id.replace(/^batch-/, "").slice(0, 8)}</span>
                      </td>
                      <td>
                        <Pill tone={HISTORY_TONE(batch.state)}>{stateText(batch.state)}</Pill>
                      </td>
                      <td>
                        <div className="ds-orch-segs ds-orch-segs-mini" role="img" aria-label={batch.progress.map((segment) => `${segment.role}: ${segment.status}`).join(", ")}>
                          {batch.progress.map((segment) => (
                            <span key={segment.role} className={segClass(segment.status)} title={`${segment.role} · ${segment.status} · ${segment.attempts}`} />
                          ))}
                        </div>
                      </td>
                      <td className="ds-orch-mono ds-orch-nowrap">
                        {batch.dispatches} <span className="ds-orch-faint">{t("({count} откр.)", { count: batch.open_dispatches })}</span>
                      </td>
                      <td className="ds-orch-mono ds-muted ds-orch-clip" title={attemptsText(batch)}>
                        {batch.next_action || "—"} <span className="ds-orch-faint">· {attemptsText(batch)}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </ScrollList>
          <KvGrid
            cols={3}
            items={[
              [t("Всего dispatch в истории"), t("{count} ({open} открыто)", { count: dispatches, open: openDispatches })],
              [t("Завершено / Отменено"), `${completed} / ${cancelled}`],
              [
                t("Контейнеры runtime"),
                <button type="button" className="ds-orch-linkbtn" id="open-container-route" onClick={() => onOpen("containers")}>
                  {containers === undefined ? t("нет данных") : t("{count} в маршруте", { count: containers })} →
                </button>,
              ],
            ]}
          />
        </Island>
      </div>
    </>
  );
}
