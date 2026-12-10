/* The left island of «Отчёты ролей» (v4 R8): the role chips, the status select, the search and the
   folded batch and order filters, the stage rows and the batch chips that filter the list. Every
   field is untrusted ledger text, rendered as text. */
import { Panel } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { roleIcon } from "../steps/ActivityViews";
import type { ReportHead, ReportsSnapshot, StageHead } from "../ws/ledger";
import { NO_FILTERS, dispatchLabel, selectStages } from "./format";
import { Dot, Pill } from "./ReportViews";
import { ROW_TONE, batchChips, clockTime, roleLabel, rowState, rowWords, shortBatch } from "./view";
import type { RowState } from "./view";

export interface RoleFilters {
  role: string;
  status: "all" | Exclude<RowState, "waiting">;
  query: string;
  batch: string;
  oldest: boolean;
}

export const NO_ROLE_FILTERS: RoleFilters = { role: "", status: "all", query: "", batch: "", oldest: false };

const ROLE_CHIPS: readonly [string, string][] = [
  ["", "Все"],
  ["qa", "QA"],
  ["review", "Review"],
  ["developer", "Developer"],
  ["architect", "Architect"],
];

/** The free search: a stage matches when its ticket, role, dispatch, batch or report outcome
    holds the text. */
function matches(stage: StageHead, report: ReportHead | undefined, query: string): boolean {
  const text = query.trim().toLowerCase();
  if (!text) return true;
  return [stage.ticket, stage.role, roleLabel(stage.role), stage.dispatch_id, stage.batch_id, report?.outcome ?? stage.state].some((field) =>
    field.toLowerCase().includes(text),
  );
}

/** The stages the filters keep, newest first unless `oldest`; the role chip matches a role name
    part, so «Review» keeps `code-review` too. */
export function filterStages(stages: readonly StageHead[], reports: Map<string, ReportHead>, filters: RoleFilters): StageHead[] {
  return selectStages(stages, reports, { ...NO_FILTERS, role: filters.role, descending: !filters.oldest }).filter((stage) => {
    const report = stage.report === null ? undefined : reports.get(stage.report);
    return (
      (!filters.batch || stage.batch_id === filters.batch) &&
      (filters.status === "all" || rowState(stage, report) === filters.status) &&
      matches(stage, report, filters.query)
    );
  });
}

export function StageList({
  ledger,
  reports,
  shown,
  filters,
  onFilters,
  more,
  onMore,
  selected,
  onSelect,
}: {
  ledger: ReportsSnapshot;
  reports: Map<string, ReportHead>;
  shown: readonly StageHead[];
  filters: RoleFilters;
  onFilters: (next: RoleFilters) => void;
  more: boolean;
  onMore: (open: boolean) => void;
  selected: string | null;
  onSelect: (dispatchId: string) => void;
}) {
  const { t, plural } = useI18n();
  const reported = ledger.stages.filter((stage) => stage.report !== null).length;
  const chips = batchChips(ledger, t);
  return (
    <Panel
      title={t("Стадии и отчёты")}
      meta={
        <span id="reports-count">
          {`${t("{shown} из {total}", { shown: shown.length, total: ledger.stages.length })} (${plural(reported, ["отчёт", "отчёта", "отчётов"], ["report", "reports"])} · ${t("{count} в работе", { count: ledger.stages.length - reported })})`}
        </span>
      }
      id="reports-list"
      className="ds-rp-island"
    >
      <div className="ds-rp-chips" id="report-types" role="group" aria-label={t("Роль")}>
        {ROLE_CHIPS.map(([role, label]) => (
          <button key={label} type="button" className="ds-rp-chip" aria-pressed={filters.role === role} onClick={() => onFilters({ ...filters, role })}>
            {role ? label : t(label)}
          </button>
        ))}
      </div>
      <div className="ds-rp-filter-row" id="report-filter-row">
        <select
          id="report-status"
          className="ds-rp-select"
          aria-label={t("Статус отчёта")}
          value={filters.status}
          onChange={(event) => onFilters({ ...filters, status: event.target.value as RoleFilters["status"] })}
        >
          <option value="all">{t("Все статусы")}</option>
          <option value="passed">{t("Пройдено")}</option>
          <option value="attention">{t("Внимание")}</option>
          <option value="blocked">{t("Заблокировано")}</option>
          <option value="working">{t("В работе")}</option>
        </select>
        <label className="ds-rp-search">
          <Icon name="search" className="ds-ic-sm" />
          <input
            id="reports-search"
            type="search"
            placeholder={t("Тикет, роль или dispatch…")}
            aria-label={t("Поиск отчёта")}
            value={filters.query}
            onChange={(event) => onFilters({ ...filters, query: event.target.value })}
          />
        </label>
        <button id="report-more" type="button" className="ds-btn ds-btn-sm" aria-expanded={more} aria-controls="report-more-filters" onClick={() => onMore(!more)}>
          {more ? t("Скрыть") : t("Ещё")}
        </button>
      </div>
      {more && (
        <div className="ds-rp-more" id="report-more-filters">
          <select id="report-batch" className="ds-rp-select" aria-label="Batch" value={filters.batch} onChange={(event) => onFilters({ ...filters, batch: event.target.value })}>
            <option value="">{t("Все batch")}</option>
            {ledger.batches.map((batch) => (
              <option key={batch.batch_id} value={batch.batch_id}>
                {`${shortBatch(batch.batch_id)} (${batch.ticket || "—"})`}
              </option>
            ))}
          </select>
          <select
            id="report-order"
            className="ds-rp-select"
            aria-label={t("Порядок")}
            value={filters.oldest ? "oldest" : "newest"}
            onChange={(event) => onFilters({ ...filters, oldest: event.target.value === "oldest" })}
          >
            <option value="newest">{t("Сначала новые")}</option>
            <option value="oldest">{t("Сначала старые")}</option>
          </select>
        </div>
      )}
      <div className="ds-rp-scroll" id="report-list" data-scroll="list" role="region" tabIndex={0} aria-label={t("Список отчётов")}>
        {shown.length === 0 ? (
          <p className="ds-rp-empty">{ledger.stages.length ? t("Отчёты по фильтрам не найдены.") : t("Отчётов ещё нет")}</p>
        ) : (
          shown.map((stage) => {
            const report = stage.report === null ? undefined : reports.get(stage.report);
            const state = rowState(stage, report);
            return (
              <button
                key={stage.dispatch_id}
                type="button"
                className="ds-rp-stage"
                data-stage={stage.dispatch_id}
                aria-pressed={stage.dispatch_id === selected}
                onClick={() => onSelect(stage.dispatch_id)}
              >
                <span className="ds-rp-role">
                  <Icon name={roleIcon(stage.role)} />
                </span>
                <span className="ds-rp-stage-main">
                  <b>{`${roleLabel(stage.role)} · ${stage.ticket || "—"}`}</b>
                  <small>{`${dispatchLabel(stage.dispatch_id)} · ${shortBatch(stage.batch_id)} · ${report?.outcome || stage.state}`}</small>
                </span>
                <Pill tone={ROW_TONE[state]}>{rowWords(stage, report, t)}</Pill>
                <span className="ds-rp-time">{clockTime(stage.at)}</span>
              </button>
            );
          })
        )}
      </div>
      <div className="ds-rp-section" id="report-batches">
        <div className="ds-rp-section-head">
          <span className="ds-rp-label">{t("Срез по batch (клик фильтрует список)")}</span>
          {filters.batch ? (
            <button type="button" className="ds-btn ds-btn-sm ds-btn-ghost" onClick={() => onFilters({ ...filters, batch: "" })}>
              {t("Сбросить")}
            </button>
          ) : (
            <span className="ds-rp-mono ds-rp-faint">{t("{count} batch в ledger", { count: ledger.batches.length })}</span>
          )}
        </div>
        {chips.length > 0 && (
          <div className="ds-rp-batches">
            {chips.map((chip) => (
              <button
                key={chip.batch_id}
                type="button"
                className="ds-rp-batch"
                data-batch={chip.batch_id}
                aria-pressed={filters.batch === chip.batch_id}
                onClick={() => onFilters({ ...filters, batch: filters.batch === chip.batch_id ? "" : chip.batch_id })}
              >
                <span className="ds-rp-batch-top">
                  <span className="ds-rp-mono">{chip.ticket}</span>
                  <Dot tone={chip.tone} />
                </span>
                <small>{chip.sub}</small>
              </button>
            ))}
          </div>
        )}
        <p className="ds-rp-foot">{t("Отчёты хранятся отдельно от решений человека; evidence и Release Gate связаны по batch.")}</p>
      </div>
    </Panel>
  );
}
