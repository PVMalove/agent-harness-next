/* The draft of `.harness/skill-profiles.json` (ADR 0044) on «Профили скиллов»: which profile a
   scope names and starts with, the skills of a profile, its budget threshold, the resolver
   dependencies it leaves open and the edits of the page. Every edit returns a new document; the
   page writes nothing until the confirmed `configuration-skill-profiles` job. The rules mirror
   harness/skill_profiles.py (`validate_config`, `resolve`, `profile_for_role`). */
import type { InstalledSkill, JsonObject } from "../ws/skillProfiles";

export interface Profile {
  skills: string[];
  ignore_mentions?: string[];
}

/** The scope of the developer session and of the default worker; a role scope is its name. */
export const INTERACTIVE = "interactive";
export const WORKER_DEFAULT = "worker.default";
export const NAME = /^[a-z0-9][a-z0-9_-]*$/;

const isObject = (value: unknown): value is JsonObject => value !== null && typeof value === "object" && !Array.isArray(value);
const clone = (document: JsonObject): JsonObject => JSON.parse(JSON.stringify(document)) as JsonObject;

export function profilesOf(document: JsonObject | null): Record<string, Profile> {
  const profiles = document?.profiles;
  if (!isObject(profiles)) return {};
  const found: Record<string, Profile> = {};
  for (const [name, profile] of Object.entries(profiles)) {
    if (!isObject(profile) || !Array.isArray(profile.skills)) continue;
    found[name] = {
      skills: profile.skills.filter((item): item is string => typeof item === "string"),
      ...(Array.isArray(profile.ignore_mentions) ? { ignore_mentions: profile.ignore_mentions.filter((item): item is string => typeof item === "string") } : {}),
    };
  }
  return found;
}

/** The profile a scope names itself; null when it names none. */
export function ownProfile(document: JsonObject | null, scope: string): string | null {
  if (!document) return null;
  const worker = isObject(document.worker) ? document.worker : {};
  const value = scope === INTERACTIVE ? document.interactive : scope === WORKER_DEFAULT ? worker.default : isObject(worker.roles) ? worker.roles[scope] : undefined;
  return typeof value === "string" ? value : null;
}

/** The profile a scope starts with: a role without its own inherits `worker.default`; null is the
    whole installed set. */
export function effectiveProfile(document: JsonObject | null, scope: string): string | null {
  const own = ownProfile(document, scope);
  if (own !== null || scope === INTERACTIVE || scope === WORKER_DEFAULT) return own;
  return ownProfile(document, WORKER_DEFAULT);
}

/** The skills a profile lists, or every installed skill for the whole set. */
export function skillsOf(document: JsonObject | null, profile: string | null, installed: readonly InstalledSkill[]): string[] {
  const found = profile === null ? undefined : profilesOf(document)[profile];
  return found ? found.skills : installed.map((skill) => skill.name);
}

/** The budget threshold of a profile: its own `budget.profiles.<name>`, else `budget.total_tokens`. */
export function limitOf(document: JsonObject | null, profile: string | null): { tokens: number; key: string } | null {
  const budget = isObject(document?.budget) ? document!.budget : null;
  const own = profile !== null && isObject(budget?.profiles) ? budget!.profiles[profile] : undefined;
  if (typeof own === "number") return { tokens: own, key: `budget.profiles.${profile}` };
  if (typeof budget?.total_tokens === "number") return { tokens: budget.total_tokens, key: "budget.total_tokens" };
  return null;
}

export interface Dependency {
  /** `err`: a hard `../<skill>/` link outside the profile; `warn`: a soft `/<skill>` mention. */
  tone: "err" | "warn";
  from: string;
  dep: string;
}

/** The dependencies a profile leaves open, as the resolver reports them. */
export function openDependencies(profile: Profile, installed: readonly InstalledSkill[]): Dependency[] {
  const members = new Set(profile.skills);
  const ignored = new Set(profile.ignore_mentions ?? []);
  const found: Dependency[] = [];
  for (const name of profile.skills) {
    const skill = installed.find((item) => item.name === name);
    if (!skill) continue;
    for (const dep of skill.hard) if (!members.has(dep)) found.push({ tone: "err", from: name, dep });
    for (const dep of skill.soft) if (!members.has(dep) && !ignored.has(dep)) found.push({ tone: "warn", from: name, dep });
  }
  return found;
}

/** Whether any profile of the document leaves a hard link open: the resolver refuses it. */
export const hardGaps = (document: JsonObject | null, installed: readonly InstalledSkill[]) =>
  Object.values(profilesOf(document)).some((profile) => openDependencies(profile, installed).some((item) => item.tone === "err"));

/** The document with `scope` naming `profile`; null removes the scope's own choice. */
export function assign(document: JsonObject, scope: string, profile: string | null): JsonObject {
  const next = clone(document);
  if (scope === INTERACTIVE) {
    if (profile === null) delete next.interactive;
    else next.interactive = profile;
    return next;
  }
  const worker: JsonObject = isObject(next.worker) ? next.worker : {};
  if (scope === WORKER_DEFAULT) {
    if (profile === null) delete worker.default;
    else worker.default = profile;
  } else {
    const roles: JsonObject = isObject(worker.roles) ? worker.roles : {};
    if (profile === null) delete roles[scope];
    else roles[scope] = profile;
    if (Object.keys(roles).length) worker.roles = roles;
    else delete worker.roles;
  }
  if (Object.keys(worker).length) next.worker = worker;
  else delete next.worker;
  return next;
}

function editProfile(document: JsonObject, name: string, edit: (profile: Profile) => Profile): JsonObject {
  const next = clone(document);
  const profiles = isObject(next.profiles) ? next.profiles : {};
  const profile = profilesOf(next)[name];
  if (!profile) return next;
  next.profiles = { ...profiles, [name]: edit(profile) };
  return next;
}

/** The document with `skill` switched in `profile`; null when it would leave the profile empty. */
export function toggleSkill(document: JsonObject, name: string, skill: string): JsonObject | null {
  const profile = profilesOf(document)[name];
  if (!profile) return null;
  const on = profile.skills.includes(skill);
  if (on && profile.skills.length === 1) return null;
  return editProfile(document, name, (old) => ({ ...old, skills: on ? old.skills.filter((item) => item !== skill) : [...old.skills, skill] }));
}

export const addSkill = (document: JsonObject, name: string, skill: string) =>
  editProfile(document, name, (old) => (old.skills.includes(skill) ? old : { ...old, skills: [...old.skills, skill] }));

export const ignoreMention = (document: JsonObject, name: string, skill: string) =>
  editProfile(document, name, (old) => ({ ...old, ignore_mentions: [...new Set([...(old.ignore_mentions ?? []), skill])] }));

/** The document with a new profile of every installed skill; the first profile also starts the
    developer session. */
export function createProfile(document: JsonObject | null, name: string, installed: readonly InstalledSkill[]): JsonObject {
  const next = document ? clone(document) : {};
  const profiles = isObject(next.profiles) ? next.profiles : {};
  next.profiles = { ...profiles, [name]: { skills: installed.map((skill) => skill.name) } };
  if (Object.keys(profiles).length === 0 && typeof next.interactive !== "string") next.interactive = name;
  return next;
}
