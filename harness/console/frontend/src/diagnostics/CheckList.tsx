/* The Diagnostics check list, design v4 R2: one island with a compact 34 px search row, the status
   filter pills with the report's counts, and the rows sorted by severity in a list that scrolls
   inside the island. A row names the check by its catalog title and its status in words (kernel
   STATE_LABELS), never the raw id or FAIL/OK. */
import { Icon } from "../icons";
import { groupLabel, useI18n } from "../i18n";
import type { CheckStatus, HealthCheck, HealthReport } from "../ws/screens";

export type CheckFilter = "all" | "problem" | "skipped" | "ok";

/** The dot of a check status (v4 «5% Точки»): a skipped check is the idle grey dot. */
export const STATUS_DOT: Readonly<Record<CheckStatus, string>> = {
  fail: "ds-dot ds-dot-err",
  warn: "ds-dot ds-dot-warn",
  skipped: "ds-dot",
  ok: "ds-dot ds-dot-ok",
};

const ORDER: Readonly<Record<CheckStatus, number>> = { fail: 0, warn: 1, skipped: 2, ok: 3 };

const inFilter = (check: HealthCheck, filter: CheckFilter): boolean =>
  filter === "all" ||
  (filter === "problem" && (check.status === "fail" || check.status === "warn")) ||
  check.status === filter;

/** The checks of `report` the filter and the query keep, the most severe first, in report order
    within one status. */
export function visibleChecks(
  report: HealthReport,
  filter: CheckFilter,
  query: string,
  group: (id: string) => string,
  title: (id: string) => string = (id) => id,
): HealthCheck[] {
  const needle = query.trim().toLowerCase();
  return report.checks
    .map((check, index) => ({ check, index }))
    .filter(
      ({ check }) =>
        inFilter(check, filter) &&
        (!needle || [check.id, title(check.id), check.group, group(check.group), check.message].join(" ").toLowerCase().includes(needle)),
    )
    .sort((a, b) => ORDER[a.check.status] - ORDER[b.check.status] || a.index - b.index)
    .map(({ check }) => check);
}

export function CheckList({
  report,
  filter,
  query,
  visible,
  selected,
  onFilter,
  onQuery,
  onSelect,
}: {
  report: HealthReport;
  filter: CheckFilter;
  query: string;
  visible: readonly HealthCheck[];
  selected: string | null;
  onFilter: (filter: CheckFilter) => void;
  onQuery: (query: string) => void;
  onSelect: (id: string) => void;
}) {
  const { t, language, state, check: checkName } = useI18n();
  const { summary } = report;
  const counts: Record<CheckFilter, number> = {
    all: report.checks.length,
    problem: summary.fail + summary.warn,
    skipped: summary.skipped,
    ok: summary.ok,
  };
  const pills: [CheckFilter, string, string | null][] = [
    ["all", t("Все"), null],
    ["problem", t("Проблемы"), "ds-dot ds-dot-err"],
    ["skipped", t("Пропущено"), "ds-dot"],
    ["ok", t("Пройдено"), "ds-dot ds-dot-ok"],
  ];
  return (
    <section className="ds-panel ds-diag-master" id="diag-checks" aria-label={t("Список проверок")}>
      <label className="ds-diag-search">
        <Icon name="search" className="ds-ic-sm" />
        <input
          type="search"
          value={query}
          placeholder={t("Найти проверку…")}
          aria-label={t("Найти проверку")}
          onChange={(event) => onQuery(event.target.value)}
        />
      </label>
      <div className="ds-diag-filters" role="group" aria-label={t("Фильтр по статусу")}>
        {pills.map(([key, label, dot]) => (
          <button
            key={key}
            className="ds-diag-fpill"
            type="button"
            aria-pressed={filter === key}
            data-diag-filter={key}
            onClick={() => onFilter(key)}
          >
            {dot && <i className={dot} aria-hidden="true" />}
            {label} {counts[key]}
          </button>
        ))}
        <span className="ds-sr" role="status" id="diag-count">
          {t("{shown} из {total}", { shown: visible.length, total: report.checks.length })}
        </span>
      </div>
      <div className="ds-panel-body ds-diag-scroll" id="diag-list" data-scroll="list" role="region" tabIndex={0} aria-label={t("Проверки")}>
        {visible.length === 0 ? (
          <div className="ds-diag-none">
            <span>{t("Нет проверок для этого фильтра")}</span>
            <button
              className="ds-btn ds-btn-sm"
              type="button"
              onClick={() => {
                onFilter("all");
                onQuery("");
              }}
            >
              {t("Сбросить")}
            </button>
          </div>
        ) : (
          visible.map((check) => (
            <button
              key={check.id}
              type="button"
              className="ds-diag-row"
              data-check={check.id}
              data-status={check.status}
              aria-pressed={check.id === selected}
              onClick={() => onSelect(check.id)}
            >
              <i className={STATUS_DOT[check.status]} aria-hidden="true" />
              <span className="ds-diag-row-main">
                <b>{checkName(check.id)}</b>
                <small>
                  {groupLabel(language, check.group)} · {check.message}
                </small>
              </span>
              <span className="ds-diag-row-end">{state(check.status)}</span>
            </button>
          ))
        )}
      </div>
    </section>
  );
}
