/* The skill_profiles.snapshot reply of «Настройка» → «Профили скиллов» (ADR 0044): the profile
   file, the resolver problems and warnings, the lock sync state, the installed skills with their
   hard `../<skill>/` and soft `/<skill>` dependencies, the profile of every scope and the
   start-context estimate of `harness context-budget --json` without its source lists. The shape
   follows harness/console/kernel/skill_profiles_snapshot.py by hand. The parser checks shapes
   only; `estimateProfile` adds the server's per-skill estimates for an edited profile. */
import { count, exact, flag, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

export type JsonObject = Record<string, unknown>;

export type LockState = "absent" | "leftover" | "synced" | "stale" | "unchecked";

export interface SkillProfilesConfig {
  path: string;
  exists: boolean;
  /** The parsed file; null when it is absent or not a JSON object. */
  document: JsonObject | null;
  /** SHA-256 of the file bytes; empty without a file. */
  sha256: string;
  /** Why the file could not be read. */
  problems: string[];
}

export interface SkillProfilesLock {
  path: string;
  exists: boolean;
  /** `unchecked` when the profile file has errors; `leftover` when built profiles outlive it. */
  state: LockState;
  /** Paths that differ from the built profiles, at most 50. */
  drift: string[];
  drift_count: number;
}

/** A scope and the profile it names and starts with; a role inherits `worker.default`. */
export interface ProfileAssignment {
  scope: string;
  role: string | null;
  profile: string | null;
  effective: string | null;
}

export interface InstalledSkill {
  name: string;
  /** Installed skills this one links as `../<skill>/`: required in the same profile. */
  hard: string[];
  /** Installed skills this one mentions as `/<skill>`: a warning outside the profile. */
  soft: string[];
  /** Metadata estimate per runtime; 0 when the runtime hides the skill. */
  tokens: Record<string, number>;
  hidden: Record<string, boolean>;
}

export interface StartContextCell {
  runtime: string;
  scope: string;
  profile: string | null;
  budget_tokens: number | null;
  total_tokens: number;
  window_share_percent: number | null;
  skills: number;
  /** Tokens per source kind: instructions, import, rule, skill, agent. */
  by_kind: Record<string, number>;
}

export interface StartContext {
  token_estimator_version: string;
  context_window_tokens: number | null;
  config_problems: string[];
  cells: StartContextCell[];
  /** Tokens per non-skill source kind of every runtime. */
  base: Record<string, Record<string, number>>;
}

export interface SkillProfilesSnapshot {
  config: SkillProfilesConfig;
  errors: string[];
  warnings: string[];
  lock: SkillProfilesLock;
  orchestration_installed: boolean;
  roles: string[];
  assignments: ProfileAssignment[];
  skills: InstalledSkill[];
  context: StartContext;
}

const record =
  (check: Check): Check =>
  (value) =>
    isObject(value) && Object.values(value).every(check);
const oneOf =
  (values: readonly string[]): Check =>
  (value) =>
    typeof value === "string" && values.includes(value);
const number: Check = (value) => typeof value === "number" && Number.isFinite(value);

const snapshot = exact({
  config: exact({
    path: string,
    exists: flag,
    document: nullable(isObject),
    sha256: string,
    problems: list(string),
  }),
  errors: list(string),
  warnings: list(string),
  lock: exact({
    path: string,
    exists: flag,
    state: oneOf(["absent", "leftover", "synced", "stale", "unchecked"]),
    drift: list(string),
    drift_count: count,
  }),
  orchestration_installed: flag,
  roles: list(string),
  assignments: list(
    exact({ scope: string, role: nullable(string), profile: nullable(string), effective: nullable(string) }),
  ),
  skills: list(
    exact({ name: string, hard: list(string), soft: list(string), tokens: record(count), hidden: record(flag) }),
  ),
  context: exact({
    token_estimator_version: string,
    context_window_tokens: nullable(count),
    config_problems: list(string),
    cells: list(
      exact({
        runtime: string,
        scope: string,
        profile: nullable(string),
        budget_tokens: nullable(count),
        total_tokens: count,
        window_share_percent: nullable(number),
        skills: count,
        by_kind: record(count),
      }),
    ),
    base: record(record(count)),
  }),
});

/** The facts of a skill_profiles.snapshot reply, or null for any other shape. */
export function parseSkillProfiles(value: unknown): SkillProfilesSnapshot | null {
  return snapshot(value) ? (value as SkillProfilesSnapshot) : null;
}

/** The start-context estimate of `runtime` for a set of installed skills: the runtime's
    non-skill sources plus each skill's metadata estimate, as `harness context-budget` adds them.
    Unknown skill names count 0. */
export function estimateProfile(facts: SkillProfilesSnapshot, runtime: string, skills: readonly string[]): number {
  const base = Object.values(facts.context.base[runtime] ?? {}).reduce((sum, tokens) => sum + tokens, 0);
  const byName = new Map(facts.skills.map((skill) => [skill.name, skill.tokens[runtime] ?? 0]));
  return skills.reduce((sum, name) => sum + (byName.get(name) ?? 0), base);
}
