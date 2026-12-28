/* «Прогоны и метрики» of the Review benchmark (ADR 0055): the stored runs, newest first, and the
   report of the selected one: recall, precision and fp_rate with the median, the range and every
   repeat, the categories with their macro average, the cost and the incomplete sessions. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { CATEGORIES, METRICS } from "../ws/reviewBenchmark";
import type { BenchmarkReport, BenchmarkRun, BenchmarkSnapshot, Spread, Usage } from "../ws/reviewBenchmark";
import { CATEGORY_LABELS, METRIC_HINT_LABELS, RUN_STATE_LABELS, RUN_STATE_TONE, USAGE_LABELS, formats, problemText } from "./model";

export function Dot({ tone }: { tone: "ok" | "warn" | "err" }) {
  return <i className={`ds-dot ds-dot-${tone}`} aria-hidden="true" />;
}

/** A wide table scrolls inside its own block, which the keyboard can reach. */
export function Table({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="ds-table-wrap ds-rb-table" role="region" tabIndex={0} aria-label={label} id={id}>
      <table className="ds-table">{children}</table>
    </div>
  );
}

/** The median with its range; a metric without a value says so once. */
export function Share({ metric }: { metric: Spread }) {
  const { t, language } = useI18n();
  const format = formats(language, t);
  return (
    <>
      <b>{format.share(metric.median)}</b>
      {metric.median !== null && <small> {format.range(metric)}</small>}
    </>
  );
}

export function RunsTab({ snapshot, selected, onSelect }: {
  snapshot: BenchmarkSnapshot;
  selected: BenchmarkRun;
  onSelect: (runId: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="ds-rb-split">
      <section className="ds-panel ds-rb-island" aria-labelledby="benchmark-runs-title">
        <div className="ds-rb-head">
          <h2 className="ds-rb-title" id="benchmark-runs-title">{t("Прогоны")}</h2>
          {snapshot.hidden > 0 && <span className="ds-rb-meta" id="benchmark-hidden">{t("ещё старых: {count}", { count: snapshot.hidden })}</span>}
        </div>
        <div className="ds-rb-list" id="benchmark-runs" data-scroll="list" role="region" tabIndex={0} aria-label={t("Прогоны")}>
          {snapshot.runs.map((run) => (
            <button
              key={run.run_id}
              type="button"
              className="ds-rb-row"
              data-run={run.run_id}
              data-state={run.state}
              aria-pressed={run.run_id === selected.run_id}
              onClick={() => onSelect(run.run_id)}
            >
              <span className="ds-rb-row-title">{run.report ? `${run.report.reviewer.label} · ${run.report.reviewer.model}` : t("Отчёт недоступен")}</span>
              <span className="ds-rb-row-sub">{run.run_id}</span>
              <span className="ds-rb-row-sub">
                <Dot tone={RUN_STATE_TONE[run.state]} /> {t(RUN_STATE_LABELS[run.state])}
                {run.report && ` · ${run.report.corpus.corpus_version} · ${run.report.corpus.split}`}
              </span>
            </button>
          ))}
        </div>
      </section>
      <section className="ds-panel ds-rb-island" id="benchmark-report" data-run={selected.run_id} aria-labelledby="benchmark-report-title">
        <div className="ds-rb-head">
          <h2 className="ds-rb-title ds-mono" id="benchmark-report-title">{selected.run_id}</h2>
          <span className="ds-tag" data-tone={RUN_STATE_TONE[selected.state]}>{t(RUN_STATE_LABELS[selected.state])}</span>
        </div>
        <div className="ds-rb-scroll" data-scroll="text" role="region" tabIndex={0} aria-label={t("Отчёт прогона")}>
          {selected.state !== "ok" && <Problem run={selected} directory={snapshot.directory} />}
          {selected.report && <Report report={selected.report} />}
        </div>
      </section>
    </div>
  );
}

function Problem({ run, directory }: { run: BenchmarkRun; directory: string }) {
  const { t } = useI18n();
  const stale = run.state === "stale";
  return (
    <div className={`ds-alert ds-rb-alert ${stale ? "ds-alert-warn" : "ds-alert-err"}`} id="benchmark-problem" role="status">
      <div>
        <b>{stale ? t("Отчёт не совпадает с фактами прогона: его нельзя сравнивать.") : t("Файлы прогона не читаются, отчёта нет.")}</b>
        <p>{problemText(t, run.problem)}</p>
        {stale && (
          <p>
            {t("Пересчитайте отчёт:")} <code>python -m benchmarks.review_benchmark score --run-dir {directory}/{run.run_id}</code>
          </p>
        )}
      </div>
    </div>
  );
}

function Report({ report }: { report: BenchmarkReport }) {
  const { t, language } = useI18n();
  const format = formats(language, t);
  const { corpus, reviewer, findings, adjudication, sessions } = report;
  return (
    <>
      <p className="ds-rb-strip" id="benchmark-manifest">
        <span>{t("Ревьюер")}: <b>{reviewer.label} · {reviewer.model} · {reviewer.runtime}</b></span>
        <span>{t("Версия корпуса")}: <b>{corpus.corpus_version} · {corpus.split}</b></span>
        <span>{t("Кейсов")}: <b>{corpus.case_ids.length}</b></span>
        <span>{t("Число повторов")}: <b>{report.repeats}</b></span>
        <span>{t("Отчёт рассчитан")}: <b>{report.generated_at}</b></span>
      </p>
      {adjudication.status === "pending" && (
        <p className="ds-alert ds-alert-warn ds-rb-alert" id="benchmark-pending" role="status">
          {t("Метрики предварительные: решения человека ждут {count} находок.", { count: adjudication.open.length })}
        </p>
      )}
      {report.incomplete_runs > 0 && (
        <div className="ds-alert ds-alert-warn ds-rb-alert" id="benchmark-incomplete" role="status">
          <div>
            <b>{t("Незавершённых сессий: {count} из {total}", { count: report.incomplete_runs, total: sessions.total })}</b>
            <p>{report.incomplete_details.map((item) => `${item.case_id} · ${item.version} · ${item.repeat}: ${item.reason}`).join("; ")}</p>
          </div>
        </div>
      )}

      <Table id="benchmark-metrics" label={t("Метрики по всем кейсам")}>
        <caption>{t("Метрики по всем кейсам")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("Метрика")}</th>
            <th scope="col">{t("Медиана")}</th>
            <th scope="col">min..max</th>
            {report.metrics.recall.per_repeat.map((_, index) => (
              <th scope="col" key={index}>{t("Повтор {n}", { n: index + 1 })}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {METRICS.map((name) => (
            <tr key={name} data-metric={name}>
              <th scope="row" title={t(METRIC_HINT_LABELS[name])}>{name}</th>
              <td><b>{format.share(report.metrics[name].median)}</b></td>
              <td>{format.range(report.metrics[name])}</td>
              {report.metrics[name].per_repeat.map((point, index) => (
                <td key={index}>{point.numerator}/{point.denominator}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </Table>

      <Table id="benchmark-categories" label={t("Метрики по категориям")}>
        <caption>{t("Метрики по категориям: медиана и min..max")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("Категория")}</th>
            {METRICS.map((name) => <th scope="col" key={name}>{name}</th>)}
          </tr>
        </thead>
        <tbody>
          {CATEGORIES.map((category) => {
            const metrics = report.categories[category];
            return metrics && (
              <tr key={category} data-category={category}>
                <th scope="row">{t(CATEGORY_LABELS[category])}</th>
                {METRICS.map((name) => (
                  <td key={name}><Share metric={metrics[name]} /></td>
                ))}
              </tr>
            );
          })}
          <tr data-category="macro_average">
            <th scope="row">macro_average</th>
            {METRICS.map((name) => {
              const macro = report.macro_average[name];
              return <td key={name}><b>{format.share(macro.value)}</b> <small>{t("категорий: {count}", { count: macro.categories })}</small></td>;
            })}
          </tr>
        </tbody>
      </Table>

      <dl className="ds-kv ds-rb-facts" id="benchmark-facts">
        {(Object.keys(USAGE_LABELS) as (keyof Usage)[]).map((name) => (
          <Fact key={name} name={name} label={t(USAGE_LABELS[name])} value={format.usage(name, report.usage[name])} />
        ))}
        <Fact name="sessions" label={t("Завершено сессий")} value={`${sessions.completed}/${sessions.total}`} />
        <Fact name="detected" label={t("Обнаружено кейсов")} value={`${report.detected.cases.length}/${corpus.case_ids.length}`} />
        <Fact
          name="findings"
          label={t("Находки")}
          value={t("всего {reported}, дублей {duplicates}, TP {tp}, FP {fp}, побочных обоснованных {other}, спорных {disputed}", {
            reported: findings.reported,
            duplicates: findings.duplicates,
            tp: findings.confirmed_tp,
            fp: findings.confirmed_fp,
            other: findings.other_valid,
            disputed: findings.disputed,
          })}
        />
      </dl>
    </>
  );
}

function Fact({ name, label, value }: { name: string; label: string; value: string }) {
  return (
    <div className="ds-kv-row" data-fact={name}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
