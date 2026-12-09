/* The fmea.snapshot parser accepts the fixture the server collector produced
   (tests/console/test_web_fixture_v4_data.py pins its shape to the collector) and refuses any
   other shape. */
import { describe, expect, test } from "vitest";
import { parseFmea } from "../../harness/console/frontend/src/ws/fmea";
import FMEA from "./fixtures/fmea-snapshot.json";

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

describe("fmea.snapshot", () => {
  test("parses the served catalog with its integrity and hooks", () => {
    const parsed = parseFmea(clone(FMEA));
    expect(parsed).not.toBeNull();
    expect(parsed!.entries.map((entry) => entry.domain)).toContain("hooks");
    expect(parsed!.domains.map((domain) => domain.id)).toEqual(["orchestration", "tooling", "hooks", "context", "qa", "fmea"]);
    expect(parsed!.entries[0]!.pytest_command).toContain(parsed!.entries[0]!.test);
    expect(parsed!.integrity.ids.state).toBe("synced");
  });

  test("parses the recent triggers newest first with their attempt and outcome", () => {
    const parsed = parseFmea(clone(FMEA));
    expect(parsed).not.toBeNull();
    expect(parsed!.journal.state).toBe("present");
    expect(parsed!.budget).toBe(2);
    const [stopped, withoutFmea, open] = parsed!.triggers;
    expect(stopped).toMatchObject({ source: "coordinator", attempt: 3, budget: 2, outcome: "stopped", reason_code: null });
    expect(withoutFmea).toMatchObject({ source: "harness", fmea_id: null, title: null, outcome: "stopped", code: "HarnessError" });
    expect(open).toMatchObject({ source: "hook", origin: "check-branch-name", outcome: "open", batch: null });
  });

  test("refuses an unknown trigger outcome or journal state", () => {
    const outcome = clone(FMEA);
    outcome.triggers[0]!.outcome = "retried";
    const state = clone(FMEA);
    state.journal.state = "broken";
    const missing = clone(FMEA) as Record<string, unknown>;
    delete missing.journal;
    for (const value of [outcome, state, missing]) expect(parseFmea(value)).toBeNull();
  });

  test("refuses an unknown domain, a missing field or an extra one", () => {
    const domain = clone(FMEA);
    domain.entries[0]!.domain = "ui";
    const missing = clone(FMEA) as Record<string, unknown>;
    delete missing.hooks;
    const extra = { ...clone(FMEA), history: [] };
    for (const value of [domain, missing, extra, null, []]) expect(parseFmea(value)).toBeNull();
  });
});
