/* The replies of the «Review benchmark» section (ADR 0055): the runs with their
   review-benchmark-report.v1, the findings of one run and the comparison of two runs. ws-schema.json types the paged text as
   a string, so the shapes follow harness/console/backend/infrastructure/review_benchmark.py and
   harness/console/backend/domain/review_benchmark.py by hand. The server checks every report
   against its raw facts and refuses a comparison across corpora; nothing here computes a metric. */
import { count, exact, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

export const CATEGORIES = ["boundary-condition", "state-invariant", "empty-invalid-data", "duplicate-idempotency"] as const;
export type Category = (typeof CATEGORIES)[number];
export const METRICS = ["recall", "precision", "fp_rate"] as const;
export type MetricName = (typeof METRICS)[number];
export const VERDICTS = ["confirmed-TP", "confirmed-FP", "other-valid-finding"] as const;
export type Verdict = (typeof VERDICTS)[number];
export const VERSIONS = ["faulty", "correct"] as const;
export type Version = (typeof VERSIONS)[number];
export const DISPUTE_REASONS = [
  "repro-missing",
  "repro-timeout",
  "repro-network",
  "repro-error",
  "repro-not-discriminating",
  "structural-mismatch",
  "correct-version",
] as const;
export type DisputeReason = (typeof DISPUTE_REASONS)[number];

/** The median and the range over the repeats; null when no repeat has a denominator. */
export interface Spread {
  median: number | null;
  min: number | null;
  max: number | null;
}
export interface Metric extends Spread {
  per_repeat: { numerator: number; denominator: number; value: number | null }[];
}
export type MetricSet = Record<MetricName, Metric>;
export interface MacroAverage {
  value: number | null;
  /** How many categories have a known median. */
  categories: number;
}
/** What the sessions cost; null when at least one session did not say. */
export interface Usage {
  duration_ms: number;
  tokens: number | null;
  cost_usd: number | null;
}
export interface BenchmarkAgent {
  label: string;
  model: string;
  runtime: string;
  tools: string[];
  instructions: { path: string; sha256: string }[];
}

/** `review-benchmark-report.v1` as the scorer wrote it. */
export interface BenchmarkReport {
  schema: string;
  run_id: string;
  run_sha256: string;
  generated_at: string;
  corpus: { corpus_version: string; split: "calibration" | "holdout"; manifest_sha256: string; case_ids: string[] };
  reviewer: BenchmarkAgent;
  budget: Record<string, number>;
  adjudicator: (BenchmarkAgent & { budget: Record<string, number> }) | null;
  repeats: number;
  sessions: { total: number; completed: number };
  incomplete_runs: number;
  incomplete_details: { case_id: string; version: Version; repeat: number; reason: string }[];
  metrics: MetricSet;
  categories: Partial<Record<Category, MetricSet>>;
  macro_average: Record<MetricName, MacroAverage>;
  detected: { cases: string[]; categories: string[] };
  findings: { reported: number; duplicates: number; confirmed_tp: number; confirmed_fp: number; other_valid: number; disputed: number };
  layers: { structural: Record<string, number>; repro: Record<string, number>; advisory: Record<string, number> };
  usage: Usage;
  adjudication: {
    status: "pending" | "complete";
    sha256: string;
    open: { finding_id: string; case_id: string; version: Version; reason: DisputeReason }[];
  };
  comparison_fingerprint: string;
}

/** `ok`: the report follows from the raw facts and the decisions. `stale`: it does not, or the
    decisions belong to another run. `invalid`: a file cannot be read, so there is no report. */
export type BenchmarkRun =
  | { run_id: string; state: "ok" | "stale"; problem: string; report: BenchmarkReport }
  | { run_id: string; state: "invalid"; problem: string; report: null };

export interface BenchmarkSnapshot {
  /** `unavailable`: this console was installed without the benchmark package. */
  state: "ready" | "unavailable";
  reason: string;
  directory: string;
  /** Older runs the snapshot leaves out. */
  hidden: number;
  runs: BenchmarkRun[];
}

export interface Compared<T> {
  baseline: T;
  variant: T;
  delta: number | null;
}
export type MetricComparison = Record<MetricName, Compared<Spread>>;

interface ComparisonBase {
  baseline: string;
  variant: string;
  reasons: { field: string; baseline: string; variant: string }[];
  provisional: boolean;
}
/** A refused comparison carries no number at all, so none can be shown as a change. */
export type Comparison =
  | (ComparisonBase & { state: "refused"; metrics: null; categories: null; macro_average: null; usage: null })
  | (ComparisonBase & {
      state: "comparable";
      metrics: MetricComparison;
      categories: Partial<Record<Category, MetricComparison>>;
      macro_average: Record<MetricName, Compared<MacroAverage>>;
      usage: Record<keyof Usage, Compared<number | null>>;
    });

/** One unique finding of a run with everything the human decides on. */
export interface BenchmarkFinding {
  finding_id: string;
  case_id: string;
  category: Category;
  language: "python" | "csharp";
  version: Version;
  repeat: number;
  file: string;
  symbol: string | null;
  line_start: number;
  line_end: number;
  invariant_id: string;
  summary: string;
  repro: string | null;
  repro_results: Record<Version, { outcome: string; invariant_id: string | null }> | null;
  /** The defect of the faulty version, as the corpus names it. */
  label: { invariant_id: string; file: string; symbol: string; lines: [number, number] };
  /** Why the machine could not confirm it; null for a machine `confirmed-TP`. */
  reason: DisputeReason | null;
  machine_verdict: Verdict | null;
  /** The verdict of the adjudicating model: advice only, it never changes a metric. */
  advice: { verdict: Verdict; rationale: string } | null;
  decision: { verdict: Verdict; adjudicated_by: string; adjudicated_at: string; rationale: string } | null;
}

export interface BenchmarkFindings {
  run_id: string;
  corpus_version: string;
  split: "calibration" | "holdout";
  /** The hash of the decisions shown here; a decision made on an older file is refused. */
  adjudications_sha256: string;
  findings: BenchmarkFinding[];
}

const oneOf =
  (values: readonly string[]): Check =>
  (value) =>
    typeof value === "string" && values.includes(value);
const isNull: Check = (value) => value === null;
const finite: Check = (value) => typeof value === "number" && Number.isFinite(value);
const amount: Check = (value) => finite(value) && (value as number) >= 0;
const share: Check = (value) => amount(value) && (value as number) <= 1;
/** An object keyed by data: every value is checked, and every key when `keys` names them. */
const record =
  (check: Check, keys?: readonly string[]): Check =>
  (value) =>
    isObject(value) && Object.entries(value).every(([key, item]) => (!keys || keys.includes(key)) && check(item));
const perMetric = (check: Check): Check => exact(Object.fromEntries(METRICS.map((name) => [name, check])));

const spread = { median: nullable(share), min: nullable(share), max: nullable(share) };
const metrics = perMetric(
  exact({ ...spread, per_repeat: list(exact({ numerator: count, denominator: count, value: nullable(share) })) }),
);
const macro = exact({ value: nullable(share), categories: count });
const agent = {
  label: string,
  model: string,
  runtime: string,
  tools: list(string),
  instructions: list(exact({ path: string, sha256: string })),
};
const version = oneOf(VERSIONS);

const report = exact({
  schema: oneOf(["review-benchmark-report.v1"]),
  run_id: string,
  run_sha256: string,
  generated_at: string,
  corpus: exact({ corpus_version: string, split: oneOf(["calibration", "holdout"]), manifest_sha256: string, case_ids: list(string) }),
  reviewer: exact(agent),
  budget: record(amount),
  adjudicator: nullable(exact({ ...agent, budget: record(amount) })),
  repeats: count,
  sessions: exact({ total: count, completed: count }),
  incomplete_runs: count,
  incomplete_details: list(exact({ case_id: string, version, repeat: count, reason: string })),
  metrics,
  categories: record(metrics, CATEGORIES),
  macro_average: perMetric(macro),
  detected: exact({ cases: list(string), categories: list(string) }),
  findings: exact({ reported: count, duplicates: count, confirmed_tp: count, confirmed_fp: count, other_valid: count, disputed: count }),
  layers: exact({ structural: record(count), repro: record(count), advisory: record(count) }),
  usage: exact({ duration_ms: count, tokens: nullable(amount), cost_usd: nullable(amount) }),
  adjudication: exact({
    status: oneOf(["pending", "complete"]),
    sha256: string,
    open: list(exact({ finding_id: string, case_id: string, version, reason: oneOf(DISPUTE_REASONS) })),
  }),
  comparison_fingerprint: string,
});

const readable = exact({ run_id: string, state: oneOf(["ok", "stale"]), problem: string, report });
const invalid = exact({ run_id: string, state: oneOf(["invalid"]), problem: string, report: isNull });
const snapshot = exact({
  state: oneOf(["ready", "unavailable"]),
  reason: string,
  directory: string,
  hidden: count,
  runs: list((value) => readable(value) || invalid(value)),
});

const verdict = oneOf(VERDICTS);
const outcome = exact({ outcome: string, invariant_id: nullable(string) });
const findings = exact({
  run_id: string,
  corpus_version: string,
  split: oneOf(["calibration", "holdout"]),
  adjudications_sha256: string,
  findings: list(
    exact({
      finding_id: string,
      case_id: string,
      category: oneOf(CATEGORIES),
      language: oneOf(["python", "csharp"]),
      version,
      repeat: count,
      file: string,
      symbol: nullable(string),
      line_start: count,
      line_end: count,
      invariant_id: string,
      summary: string,
      repro: nullable(string),
      repro_results: nullable(exact({ faulty: outcome, correct: outcome })),
      label: exact({
        invariant_id: string,
        file: string,
        symbol: string,
        lines: (value) => list(count)(value) && (value as unknown[]).length === 2,
      }),
      reason: nullable(oneOf(DISPUTE_REASONS)),
      machine_verdict: nullable(verdict),
      advice: nullable(exact({ verdict, rationale: string })),
      decision: nullable(exact({ verdict, adjudicated_by: string, adjudicated_at: string, rationale: string })),
    }),
  ),
});

const compared = (check: Check): Check => exact({ baseline: check, variant: check, delta: nullable(finite) });
const comparedMetrics = perMetric(compared(exact(spread)));
const comparison = {
  baseline: string,
  variant: string,
  reasons: list(exact({ field: string, baseline: string, variant: string })),
};
const refused = exact({
  ...comparison,
  state: oneOf(["refused"]),
  provisional: (value) => value === false,
  metrics: isNull,
  categories: isNull,
  macro_average: isNull,
  usage: isNull,
});
const comparable = exact({
  ...comparison,
  state: oneOf(["comparable"]),
  provisional: (value) => typeof value === "boolean",
  metrics: comparedMetrics,
  categories: record(comparedMetrics, CATEGORIES),
  macro_average: perMetric(compared(macro)),
  usage: exact({ duration_ms: compared(count), tokens: compared(nullable(amount)), cost_usd: compared(nullable(amount)) }),
});

/** The facts of a review_benchmark.snapshot reply, or null for any other shape. */
export function parseBenchmark(value: unknown): BenchmarkSnapshot | null {
  return snapshot(value) ? (value as BenchmarkSnapshot) : null;
}

/** The facts of a review_benchmark.findings reply, or null for any other shape. */
export function parseFindings(value: unknown): BenchmarkFindings | null {
  return findings(value) ? (value as BenchmarkFindings) : null;
}

/** The facts of a review_benchmark.compare reply, or null for any other shape. */
export function parseComparison(value: unknown): Comparison | null {
  return refused(value) || comparable(value) ? (value as Comparison) : null;
}
