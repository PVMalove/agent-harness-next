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
    expect(parsed!.steps.map((step) => step.step)).toEqual([0, 1, 2]);
    expect(parsed!.steps[1]!.files[0]!.via).toEqual({ path: "a.py", edge: "imports" });
    expect(parsed!.outside.map((item) => item.path)).toEqual(["far.py"]);
    expect(parsed!.budgets.repo_map_max_tokens).toBe(4000);
  });

  test("refuses an unknown edge or seed source", () => {
    const edge = clone(CONTEXT_MAP);
    edge.outside[0]!.via.edge = "calls";
    const seed = clone(CONTEXT_MAP) as unknown as { seeds: Record<string, number> };
    seed.seeds.ticket = 1;
    for (const value of [edge, seed, "map"]) expect(parseContextMap(value)).toBeNull();
  });
});
