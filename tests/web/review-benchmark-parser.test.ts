/* The Review benchmark parsers accept the replies the server gives
   (tests/console/test_web_fixture_v4_data.py pins the fixtures to it) and refuse any other shape,
   above all a refused comparison that still carries a number. */
import { describe, expect, test } from "vitest";
import { parseBenchmark, parseComparison } from "../../harness/console/frontend/src/ws/reviewBenchmark";
import COMPARE from "./fixtures/review-benchmark-compare.json";
import RUNS from "./fixtures/review-benchmark-runs.json";

type Json = Record<string, any>;
const clone = (value: unknown): Json => JSON.parse(JSON.stringify(value)) as Json;
const REFUSED = {
  baseline: COMPARE.baseline,
  variant: COMPARE.variant,
  state: "refused",
  reasons: [{ field: "corpus_version", baseline: "0.9.0", variant: "1.0.0" }],
  provisional: false,
  metrics: null,
  categories: null,
  macro_average: null,
  usage: null,
};

describe("review_benchmark.snapshot", () => {
  test("parses the runs of every state", () => {
    expect(parseBenchmark(clone(RUNS))!.runs.map((run) => run.state)).toEqual(["ok", "ok", "ok", "stale", "invalid"]);
    expect(parseBenchmark({ state: "unavailable", reason: "package-missing", directory: "", hidden: 0, runs: [] })!.state).toBe("unavailable");
  });

  test("refuses another report schema, a share above one, an unknown category and a lost report", () => {
    const broken: ((value: Json) => void)[] = [
      (value) => (value.runs[0].report.schema = "stage-evidence"),
      (value) => (value.runs[0].report.metrics.recall.median = 1.5),
      (value) => (value.runs[0].report.categories.network = value.runs[0].report.metrics),
      (value) => (value.runs[0].report = null),
      (value) => (value.runs[4].report = value.runs[0].report),
      (value) => (value.runs[0].state = "fine"),
      (value) => delete value.directory,
      (value) => (value.extra = 1),
    ];
    for (const change of broken) {
      const value = clone(RUNS);
      change(value);
      expect(parseBenchmark(value), String(change)).toBeNull();
    }
  });
});

describe("review_benchmark.compare", () => {
  test("parses a comparison and a refusal", () => {
    expect(parseComparison(clone(COMPARE))!.state).toBe("comparable");
    expect(parseComparison(REFUSED)!.reasons[0]!.field).toBe("corpus_version");
  });

  test("a refusal with a number and a comparison without one are both refused", () => {
    expect(parseComparison({ ...REFUSED, metrics: COMPARE.metrics })).toBeNull();
    expect(parseComparison({ ...REFUSED, usage: COMPARE.usage })).toBeNull();
    expect(parseComparison({ ...clone(COMPARE), metrics: null })).toBeNull();
    expect(parseComparison({ ...clone(COMPARE), state: "better" })).toBeNull();
  });
});
