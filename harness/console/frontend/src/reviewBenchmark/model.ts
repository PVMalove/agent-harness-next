/* The wording and the number formats of the «Review benchmark» section. Every figure is the
   server's; an absent one is «нет данных», never a zero. */
import type { I18n, Language } from "../i18n";
import type { BenchmarkFinding, BenchmarkRun, Category, DisputeReason, MetricName, Spread, Usage, Verdict } from "../ws/reviewBenchmark";

type Translate = I18n["t"];
export type ReadableRun = Extract<BenchmarkRun, { state: "ok" | "stale" }>;

/** The metric names are terms of ADR 0055 and stay as they are; the hint says how to read one. */
export const METRIC_HINT_LABELS: Readonly<Record<MetricName, string>> = {
  recall: "Доля дефектных версий, где найден дефект; больше — лучше",
  precision: "Доля подтверждённых дефектов среди решённых находок; больше — лучше",
  fp_rate: "Доля исправленных версий с ложным срабатыванием; меньше — лучше",
};

export const CATEGORY_LABELS: Readonly<Record<Category, string>> = {
  "boundary-condition": "Границы и условия",
  "state-invariant": "Состояния и инварианты",
  "empty-invalid-data": "Пустые и ошибочные данные",
  "duplicate-idempotency": "Дубликаты и идемпотентность",
};

export const USAGE_LABELS: Readonly<Record<keyof Usage, string>> = {
  duration_ms: "Время сессий",
  tokens: "Токены",
  cost_usd: "Стоимость сессий",
};

export const RUN_STATE_LABELS: Readonly<Record<BenchmarkRun["state"], string>> = {
  ok: "Отчёт сверен",
  stale: "Отчёт устарел",
  invalid: "Не читается",
};
export const RUN_STATE_TONE: Readonly<Record<BenchmarkRun["state"], "ok" | "warn" | "err">> = { ok: "ok", stale: "warn", invalid: "err" };

const PROBLEM_LABELS: Readonly<Record<string, string>> = {
  "report-outdated": "report.json не следует из run.json и adjudications.json",
  "run-id-mismatch": "Идентификатор прогона не совпадает с именем каталога",
};

/** Why a run is stale or invalid: a known code in words, else the server's own message. */
export const problemText = (t: Translate, problem: string): string => {
  const label = PROBLEM_LABELS[problem];
  return label === undefined ? problem : t(label);
};

const REASON_LABELS: Readonly<Record<string, string>> = {
  corpus_version: "Версия корпуса",
  split: "Набор корпуса",
  manifest_sha256: "Манифест корпуса",
  case_ids: "Состав кейсов",
  repeats: "Число повторов",
  budget: "Бюджет ревьюера",
  run_state: "Состояние прогона",
  run_id: "Один и тот же прогон",
  comparison_fingerprint: "Отпечаток сравнения",
};

export const reasonText = (t: Translate, field: string): string => {
  const label = REASON_LABELS[field];
  return label === undefined ? field : t(label);
};

/** Values of a refusal the section has words for: the states of the runs. */
export const reasonValue = (t: Translate, field: string, value: string): string =>
  field === "run_state" && value in RUN_STATE_LABELS ? t(RUN_STATE_LABELS[value as BenchmarkRun["state"]]) : value;

export const VERDICT_LABELS: Readonly<Record<Verdict, string>> = {
  "confirmed-TP": "дефект подтверждён",
  "confirmed-FP": "ложное срабатывание",
  "other-valid-finding": "другое обоснованное замечание",
};

export const DISPUTE_LABELS: Readonly<Record<DisputeReason, string>> = {
  "repro-missing": "Место совпало с дефектом, но repro нет",
  "repro-timeout": "Repro не уложился в лимит времени",
  "repro-network": "Repro обратился к сети",
  "repro-error": "Repro завершился ошибкой",
  "repro-not-discriminating": "Repro не различает версии",
  "structural-mismatch": "Место или инвариант не совпали с дефектом",
  "correct-version": "Побочная находка на исправленной версии",
};

export const FILTERS = ["pending", "side", "all"] as const;
export type FindingFilter = (typeof FILTERS)[number];
export const FILTER_LABELS: Readonly<Record<FindingFilter, string>> = {
  pending: "Ждут решения",
  side: "Побочные",
  all: "Все",
};

/** `pending`: neither the machine nor a human gave a verdict. `side`: found on the correct version. */
export const filterFindings = (findings: readonly BenchmarkFinding[], filter: FindingFilter): BenchmarkFinding[] =>
  findings.filter(
    (item) =>
      filter === "all" ||
      (filter === "side" ? item.reason === "correct-version" : item.machine_verdict === null && item.decision === null),
  );

/** The number formats of one language. */
export function formats(language: Language, t: Translate) {
  const none = t("нет данных");
  const percent = new Intl.NumberFormat(language, { style: "percent", maximumFractionDigits: 1 });
  const points = new Intl.NumberFormat(language, { maximumFractionDigits: 1, signDisplay: "exceptZero" });
  const whole = new Intl.NumberFormat(language, { maximumFractionDigits: 0 });
  const seconds = new Intl.NumberFormat(language, { maximumFractionDigits: 1 });
  const cost = new Intl.NumberFormat(language, { style: "currency", currency: "USD", maximumFractionDigits: 4 });
  const share = (value: number | null) => (value === null ? none : percent.format(value));
  const usage = (name: keyof Usage, value: number | null) => {
    if (value === null) return none;
    if (name === "duration_ms") return `${seconds.format(value / 1000)} ${t("с")}`;
    return name === "tokens" ? whole.format(value) : cost.format(value);
  };
  return {
    share,
    range: (metric: Spread) => (metric.min === null || metric.max === null ? none : `${share(metric.min)}..${share(metric.max)}`),
    /** A difference of two shares in percentage points, always with its sign. */
    delta: (value: number | null) => (value === null ? none : `${points.format(value * 100)} ${t("п.п.")}`),
    usage,
    usageDelta: (name: keyof Usage, value: number | null) =>
      value === null ? none : `${value > 0 ? "+" : ""}${usage(name, value)}`,
  };
}

/** The runs whose files parse: only they can be compared. */
export const readableRuns = (runs: readonly BenchmarkRun[]): ReadableRun[] =>
  runs.filter((run): run is ReadableRun => run.state !== "invalid");

/** What the comparison opens with: the newest run against the newest older one of the same corpus,
    or against the next run when there is none, so the server explains why they differ. */
export function defaultPair(runs: readonly BenchmarkRun[]): { baseline: string; variant: string } | null {
  const [variant, ...older] = readableRuns(runs);
  if (!variant || older.length === 0) return null;
  const same = older.find((run) => run.report.comparison_fingerprint === variant.report.comparison_fingerprint);
  return { baseline: (same ?? older[0]!).run_id, variant: variant.run_id };
}

export const runLabel = (run: ReadableRun): string => `${run.run_id} · ${run.report.reviewer.label} · ${run.report.corpus.corpus_version}`;
