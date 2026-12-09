/* The skill_profiles.snapshot parser accepts the fixture the server collector produced
   (tests/console/test_web_fixture_v4_data.py pins its shape to the collector) and refuses any
   other shape. */
import { describe, expect, test } from "vitest";
import { estimateProfile, parseSkillProfiles } from "../../harness/console/frontend/src/ws/skillProfiles";
import SKILL_PROFILES from "./fixtures/skill-profiles.json";

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

describe("skill_profiles.snapshot", () => {
  test("parses the profiles, the lock state and the estimate", () => {
    const parsed = parseSkillProfiles(clone(SKILL_PROFILES));
    expect(parsed).not.toBeNull();
    expect(parsed!.lock.state).toBe("stale");
    expect(parsed!.skills.find((skill) => skill.name === "alpha")).toMatchObject({ hard: ["beta"], soft: ["gamma"] });
    expect(parsed!.assignments.map((row) => row.scope)).toContain("worker.roles.qa");
  });

  test("adds the per-skill estimates to the runtime base as the server does", () => {
    const parsed = parseSkillProfiles(clone(SKILL_PROFILES))!;
    const full = parsed.context.cells.find((cell) => cell.runtime === "claude" && cell.scope === "full")!;
    const all = parsed.skills.map((skill) => skill.name);
    expect(estimateProfile(parsed, "claude", all)).toBe(full.total_tokens);
    const core = parsed.context.cells.find((cell) => cell.runtime === "claude" && cell.profile === "core")!;
    expect(estimateProfile(parsed, "claude", ["alpha", "beta"])).toBe(core.total_tokens);
    expect(estimateProfile(parsed, "claude", ["unknown"])).toBe(full.total_tokens - full.by_kind.skill!);
  });

  test("refuses an unknown lock state or a non-numeric estimate", () => {
    const state = clone(SKILL_PROFILES);
    state.lock.state = "fresh";
    const tokens = clone(SKILL_PROFILES) as unknown as { skills: { tokens: Record<string, unknown> }[] };
    tokens.skills[0]!.tokens.claude = "13";
    for (const value of [state, tokens, {}]) expect(parseSkillProfiles(value)).toBeNull();
  });
});
