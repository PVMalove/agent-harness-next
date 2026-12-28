/* «Сравнение» of the Review benchmark (ADR 0055): a variant against a baseline. The server decides
   whether the two runs measured the same corpus; a refusal shows what differs and no number, so a
   change of the corpus never reads as an improvement or a regression. */
import { ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { useLazyScreen } from "../steps/useLazyScreen";
import { CATEGORIES, METRICS, parseComparison } from "../ws/reviewBenchmark";
import type { BenchmarkRun, Comparison, MetricComparison, MetricName, Usage } from "../ws/reviewBenchmark";
import { Table } from "./RunsTab";
import { CATEGORY_LABELS, METRIC_HINT_LABELS, USAGE_LABELS, formats, readableRuns, reasonText, reasonValue, runLabel } from "./model";

export interface Pair {
  baseline: string;
  variant: string;
}

export function CompareTab({ runs, pair, round, onPair }: {
  runs: readonly BenchmarkRun[];
  pair: Pair | null;
  /** Grows with every new run list, so the comparison follows a new decision. */
  round: number;
  onPair: (pair: Pair) => void;
}) {
  const { t } = useI18n();
  const found = useLazyScreen(
    { type: "review_benchmark.compare", params: { baseline: pair?.baseline ?? "", variant: pair?.variant ?? "" } },
    parseComparison,
    pair !== null,
    round,
  );
  if (!pair) {
    return (
      <section className="ds-panel ds-panel-fill">
        <p className="ds-empty" id="benchmark-compare-empty">{t("Для сравнения нужны два прогона с читаемыми отчётами.")}</p>
      </section>
    );
  }
  const select = (side: keyof Pair, label: string) => (
    <label className="ds-rb-field">
      <span>{label}</span>
      <select id={`benchmark-${side}`} className="ds-select" value={pair[side]} onChange={(event) => onPair({ ...pair, [side]: event.target.value })}>
        {readableRuns(runs).map((run) => <option key={run.run_id} value={run.run_id}>{runLabel(run)}</option>)}
      </select>
    </label>
  );
  return (
    <section className="ds-panel ds-panel-fill ds-rb-island" id="benchmark-compare" aria-label={t("Сравнение прогонов")}>
      <div className="ds-rb-fields">
        {select("baseline", t("Базовый прогон (baseline)"))}
        {select("variant", t("Вариант (variant)"))}
      </div>
      <div className="ds-rb-scroll" data-scroll="text" role="region" tabIndex={0} aria-label={t("Результат сравнения")}>
        <ScreenState screen={found} noun="Сравнение недоступно" />
        {found.data?.state === "refused" && <Refused comparison={found.data} />}
        {found.data?.state === "comparable" && <Compared comparison={found.data} />}
      </div>
    </section>
  );
}

function Refused({ comparison }: { comparison: Comparison }) {
  const { t } = useI18n();
  return (
    <div id="benchmark-refused">
      <div className="ds-alert ds-alert-err ds-rb-alert" role="alert">
        <div>
          <b>{t("Эти прогоны нельзя сравнивать")}</b>
          <p>{t("Разница метрик не показана: она не была бы ни улучшением, ни регрессом.")}</p>
        </div>
      </div>
      <Table id="benchmark-reasons" label={t("Чем различаются прогоны")}>
        <caption>{t("Чем различаются прогоны")}</caption>
        <thead>
          <tr><th scope="col">{t("Причина")}</th><th scope="col">baseline</th><th scope="col">variant</th></tr>
        </thead>
        <tbody>
          {comparison.reasons.map((reason) => (
            <tr key={reason.field} data-reason={reason.field}>
              <th scope="row">{reasonText(t, reason.field)}</th>
              <td className="ds-table-wrapcell">{reasonValue(t, reason.field, reason.baseline)}</td>
              <td className="ds-table-wrapcell">{reasonValue(t, reason.field, reason.variant)}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}

function Compared({ comparison }: { comparison: Extract<Comparison, { state: "comparable" }> }) {
  const { t, language } = useI18n();
  const format = formats(language, t);
  const rows = (metrics: MetricComparison, scope: string, title: string) =>
    METRICS.map((name: MetricName) => {
      const { baseline, variant, delta } = metrics[name];
      return (
        <tr key={`${scope}-${name}`} data-scope={scope} data-metric={name}>
          <th scope="row">{title}</th>
          <td title={t(METRIC_HINT_LABELS[name])}>{name}</td>
          <td><b>{format.share(baseline.median)}</b> <small>{format.range(baseline)}</small></td>
          <td><b>{format.share(variant.median)}</b> <small>{format.range(variant)}</small></td>
          <td data-delta>{format.delta(delta)}</td>
        </tr>
      );
    });
  return (
    <div id="benchmark-comparable">
      {comparison.provisional && (
        <p className="ds-alert ds-alert-warn ds-rb-alert" id="benchmark-provisional" role="status">
          {t("Сравнение предварительное: есть находки без решения человека или незавершённые сессии.")}
        </p>
      )}
      <Table id="benchmark-comparison" label={t("Метрики двух прогонов")}>
        <caption>{t("Медиана и min..max; разница — variant минус baseline. recall и precision: больше — лучше, fp_rate: меньше — лучше.")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("Категория")}</th>
            <th scope="col">{t("Метрика")}</th>
            <th scope="col">baseline</th>
            <th scope="col">variant</th>
            <th scope="col">{t("Разница")}</th>
          </tr>
        </thead>
        <tbody>
          {rows(comparison.metrics, "all", t("Все кейсы"))}
          {METRICS.map((name) => {
            const { baseline, variant, delta } = comparison.macro_average[name];
            return (
              <tr key={`macro-${name}`} data-scope="macro_average" data-metric={name}>
                <th scope="row">macro_average</th>
                <td title={t(METRIC_HINT_LABELS[name])}>{name}</td>
                {[baseline, variant].map((side, index) => (
                  <td key={index}><b>{format.share(side.value)}</b> <small>{t("категорий: {count}", { count: side.categories })}</small></td>
                ))}
                <td data-delta>{format.delta(delta)}</td>
              </tr>
            );
          })}
          {CATEGORIES.map((category) => {
            const metrics = comparison.categories[category];
            return metrics && rows(metrics, category, t(CATEGORY_LABELS[category]));
          })}
          {(Object.keys(USAGE_LABELS) as (keyof Usage)[]).map((name) => {
            const { baseline, variant, delta } = comparison.usage[name];
            return (
              <tr key={name} data-scope="usage" data-metric={name}>
                <th scope="row">{t("Затраты")}</th>
                <td>{t(USAGE_LABELS[name])}</td>
                <td>{format.usage(name, baseline)}</td>
                <td>{format.usage(name, variant)}</td>
                <td data-delta>{format.usageDelta(name, delta)}</td>
              </tr>
            );
          })}
        </tbody>
      </Table>
    </div>
  );
}
