/* The context_package.map parser accepts the fixture the server collector produced
   (tests/console/test_web_fixture_v4_data.py pins its shape to the collector) and refuses any
   other shape. */
import { describe, expect, test } from "vitest";
import { parseContextMap } from "../../harness/console/frontend/src/ws/contextMap";
import CONTEXT_MAP from "./fixtures/context-map.json";

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

describe("context_package.map", () => {
  test("parses the steps, the files beyond the depth and the budgets", () => {
    const parsed = parseContextMap(clone(CONTEXT_MAP));
    expect(parsed).not.toBeNull();
    expect(parsed!.steps.map((step) => step.step)).toEqual([0, 1]);
    expect(parsed!.steps[1]!.files[0]!.via).toEqual({
      path: "a.py", edge: "imports", kind: "import", confidence: "high",
    });
    expect(parsed!.outside.map((item) => item.path)).toEqual(["far.py"]);
    expect(parsed!.budgets.repo_map_max_tokens).toBe(4000);
    expect(parsed!.budgets.symbol_graph_depth).toBe(2);
  });

  test("parses the edge confidence, the files left out and the general map comparison", () => {
    const parsed = parseContextMap(clone(CONTEXT_MAP))!;
    expect(parsed.steps[1]!.files.map((file) => file.via!.confidence)).toEqual(["high", "medium", "low"]);
    expect(parsed.edge_confidence).toEqual({ high: 1, medium: 2, low: 1, unknown: 0 });
    expect(parsed.excluded.map((item) => item.reason)).toEqual(["budget", "unreachable", "no-path"]);
    expect(parsed.selection!.policy_allowed).toBe(7);
    expect([parsed.selection!.budget_excluded, parsed.selection!.unreachable, parsed.selection!.no_path]).toEqual([1, 1, 1]);
    expect([parsed.budgets.repo_map_tokens, parsed.budgets.package_max_tokens]).toEqual([3900, 80000]);
    expect([parsed.general!.both, parsed.general!.task_only, parsed.general!.general_only]).toEqual([2, 2, 1]);
  });

  test("reads a package before schema version 5", () => {
    const old = clone(CONTEXT_MAP) as unknown as Record<string, unknown>;
    Object.assign(old, { selection: null, excluded: [], general: null });
    (old.budgets as Record<string, unknown>).symbol_graph_depth = null;
    const unknown = { path: "c.py", edge: "references", kind: "name-ref", confidence: "unknown" };
    (old.outside as { via: unknown }[])[0]!.via = unknown;
    expect(parseContextMap(old)).not.toBeNull();
  });

  test("refuses an unknown edge, confidence, reason, seed source or invalid utility_score", () => {
    const edge = clone(CONTEXT_MAP);
    edge.outside[0]!.via.edge = "calls";
    const confidence = clone(CONTEXT_MAP);
    confidence.outside[0]!.via.confidence = "certain";
    const reason = clone(CONTEXT_MAP);
    reason.excluded[0]!.reason = "policy";
    const seed = clone(CONTEXT_MAP) as unknown as { seeds: Record<string, number> };
    seed.seeds.ticket = 1;
    const tooHigh = clone(CONTEXT_MAP);
    (tooHigh.steps[0]!.files[0] as Record<string, unknown>).utility_score = 11;
    const tooLow = clone(CONTEXT_MAP);
    (tooLow.steps[0]!.files[0] as Record<string, unknown>).utility_score = 0;
    const badType = clone(CONTEXT_MAP);
    (badType.steps[0]!.files[0] as Record<string, unknown>).utility_score = "8";
    for (const value of [edge, confidence, reason, seed, tooHigh, tooLow, badType, "map"]) {
      expect(parseContextMap(value)).toBeNull();
    }
    const legacy = clone(CONTEXT_MAP);
    delete (legacy.steps[0]!.files[0] as Record<string, unknown>).utility_score;
    expect(parseContextMap(legacy)).not.toBeNull();
  });
});
