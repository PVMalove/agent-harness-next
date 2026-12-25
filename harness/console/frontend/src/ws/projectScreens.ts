/* The Open Project, Update Harness, Configuration and Help snapshots. ws-schema.json types the
   paged snapshot text as a string, so the shapes follow the kernel wire codecs by hand:
   kernel/open_project_snapshot.py, kernel/update_harness_snapshot.py,
   kernel/configuration_snapshot.py and kernel/help_text.py (`to_payload`). The parsers only check
   shapes; a configuration document arrives with every secret already masked by the server. */
import { count, exact, flag, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";
import { harnessState } from "./screens";
import type { HarnessOverview } from "./screens";
import { isStoreFacts } from "./types";
import type { StoreFacts } from "./types";

export type SetupAction = "init" | "adopt" | "update";
export const SETUP_ACTIONS: readonly SetupAction[] = ["init", "adopt", "update"];

export interface ProjectTarget {
  repo: string;
  action: SetupAction;
  capabilities: string[];
  conflicts: string[];
  found: string[];
}

export interface Candidate {
  path: string;
  installed: boolean;
  current: boolean;
  /** `harness console --web <path>`: the server's own command line. */
  command: string;
  /** A linked Git worktree: its `.git` is a file. */
  worktree: boolean;
  /** The checked-out branch of HEAD; null when detached or unread. */
  branch: string | null;
  /** The short commit of HEAD; null when unread. */
  commit: string | null;
  /** The installed version of `harness.lock`; "" when not installed or unread. */
  version: string;
  /** The tracker type `.harness/project.json` declares; "" when none. */
  tracker: string;
  /** The origin remote as `host/project`, without credentials; "" when none. */
  remote: string;
}

/** What installing one capability brings, as its resolved install plan lists it
    (kernel/project_target.py `CapabilityContents`). */
export interface CapabilityContents {
  /** The managed files harness.lock tracks. */
  files: number;
  skills: number;
  /** The hook scripts the runtime settings wire; 0 for a capability that seeds no hooks. */
  hooks: number;
}

export interface OpenProjectFacts {
  repo: string;
  target: ProjectTarget | null;
  error: string;
  blockers: Record<string, string[]>;
  candidates: Candidate[];
  /** Per capability; one the package cannot resolve is absent. */
  contents: Record<string, CapabilityContents>;
}

export interface UpdateHarnessFacts {
  state: HarnessOverview["state"];
  package_version: string;
  /** The `harness diff --json` report, or null when the harness is not installed. */
  drift: Record<string, unknown> | null;
  /** The runtime-store authority of the project; null when unread. */
  store: StoreFacts | null;
  /** The ledger schema an update migrates the store to; null when unknown. */
  store_target_schema: number | null;
  /** The lines the update adds and removes in each listed file; a binary file is absent. */
  diff_stats: Record<string, DiffStat>;
}

export interface DiffStat {
  added: number;
  removed: number;
}

export interface UpdateDiff {
  path: string;
  text: string;
}

export type JsonObject = Record<string, unknown>;

export interface ConfigFile {
  exists: boolean;
  digest: string;
  document: JsonObject;
  error: string;
}

export interface AdapterStatus {
  path: string;
  status: string;
  problem: string | null;
}

export interface AdapterPreview {
  adapters: AdapterStatus[];
  capabilities: string[];
  fingerprint: string;
  text: string;
  blocked: boolean;
  reason: string;
}

export const CONFIG_NAMES = ["project.json", "orchestration.json"] as const;
export type ConfigName = (typeof CONFIG_NAMES)[number];

/** One parameter of the Settings wizard (kernel/configuration_wizard.py): a real schema path. */
export interface WizardParam {
  group: string;
  file: ConfigName;
  path: string[];
  label: string;
  type: string;
  /** The scalar type of the items of a list or of the values of a map; absent or null otherwise. */
  item_type?: string | null;
  choices: (string | number | boolean)[];
  default: unknown;
  minimum: number | null;
  maximum?: number | null;
  description: string;
  /** The console recommendation of the shared wizard steps; null without one. Absent from a
      server older than the console. */
  recommendation?: { value: unknown; reason: string } | null;
}

/** A saved configuration version of `.harness/config_versions` (ConfigurationStore.versions). */
export interface ConfigVersion {
  id: string;
  created_at: string;
  description: string;
  files: string[];
  package_version: string;
  problem: string;
}

/** The masked content of the selected version, or `files` empty with the reason in `error`. */
export interface SelectedVersion {
  id: string;
  error: string;
  files: Partial<Record<ConfigName, ConfigFile>>;
}

export interface ConfigurationFacts {
  schema_installed: boolean;
  orchestration_installed: boolean;
  transaction_pending: boolean;
  store_root: string;
  files: Record<ConfigName, ConfigFile>;
  adapters: { preview: AdapterPreview | null; error: string };
  /** The wizard parameter catalog; absent or null from a server without it. */
  wizard?: WizardParam[] | null;
  /** The saved versions, newest first; absent from a server without them. */
  versions?: ConfigVersion[];
  /** The content of the version a `version` request selected. */
  version?: SelectedVersion;
  /** The generated `.harness/hook-policy.json` (kernel/configuration_snapshot.py
      `read_hook_policy`); absent from a server without it. */
  hook_policy?: HookPolicyFacts;
  /** Read-only snapshot of `.harness/standards.json` (kernel/standards_snapshot.py); absent from
      a server without it. */
  standards?: StandardsFacts;
  /** Per adapter of the preview: the CLI it starts and whether it is found; absent from a server
      without it. */
  adapter_cli?: AdapterCli[];
}

export interface StandardsSchemaInfo {
  languages: string[];
  technologies: string[];
  scale_profiles: string[];
  architectures: string[];
  custom_technology_pattern: string;
}

export interface StandardsFacts {
  path: string;
  exists: boolean;
  sha256: string;
  document: JsonObject;
  problems: string[];
  index_exists: boolean;
  schema: StandardsSchemaInfo;
}

export interface HookPolicyFacts {
  path: string;
  exists: boolean;
  schema: number | null;
  profile: string | null;
  escalations: number;
  critical_guards: number;
  /** The hook scripts whose digests the file pins. */
  hooks: number;
  /** `hook_policy_sha256` of the file; empty without one. */
  sha256: string;
  /** Why the file could not be read; empty otherwise. */
  error: string;
}

export interface AdapterCli {
  path: string;
  /** The CLI the adapter starts; "" for an adapter run by the harness's own Python, null when
      unknown. */
  cli: string | null;
  /** Whether the CLI is in PATH (or ~/.local/bin); null when there is nothing to look for. */
  found: boolean | null;
}

export interface HelpSection {
  title: string;
  markdown: string;
}

export interface HelpSections {
  language: "ru" | "en";
  intro: string;
  sections: HelpSection[];
}

const strings = list(string);
const target = exact({
  repo: string,
  action: (value) => (SETUP_ACTIONS as readonly unknown[]).includes(value),
  capabilities: strings,
  conflicts: strings,
  found: strings,
});
const capabilityContents = exact({ files: count, skills: count, hooks: count });
const openProject = exact({
  repo: string,
  target: nullable(target),
  error: string,
  blockers: (value) => isObject(value) && Object.values(value).every(strings),
  candidates: list(
    exact({
      path: string,
      installed: flag,
      current: flag,
      command: string,
      worktree: flag,
      branch: nullable(string),
      commit: nullable(string),
      version: string,
      tracker: string,
      remote: string,
    }),
  ),
  contents: (value) => isObject(value) && Object.values(value).every(capabilityContents),
});
const storeFacts: Check = (value) => isStoreFacts(value);
const diffStat = exact({ added: count, removed: count });
const updateHarness = exact({
  state: harnessState,
  package_version: string,
  drift: nullable(isObject),
  store: nullable(storeFacts),
  store_target_schema: nullable(count),
  diff_stats: (value) => isObject(value) && Object.values(value).every(diffStat),
});
const updateDiff = exact({ path: string, text: string });
const configFile = exact({ exists: flag, digest: string, document: isObject, error: string });
const preview = exact({
  adapters: list(exact({ path: string, status: string, problem: nullable(string) })),
  capabilities: strings,
  fingerprint: string,
  text: string,
  blocked: flag,
  reason: string,
});
const configuration = exact({
  schema_installed: flag,
  orchestration_installed: flag,
  transaction_pending: flag,
  store_root: string,
  files: exact(Object.fromEntries(CONFIG_NAMES.map((name) => [name, configFile])) as Record<string, Check>),
  adapters: exact({ preview: nullable(preview), error: string }),
});
const help = exact({
  language: (value) => value === "ru" || value === "en",
  intro: string,
  sections: list(exact({ title: string, markdown: string })),
});

/** The facts of an open_project.snapshot reply, or null for any other shape. */
export function parseOpenProject(value: unknown): OpenProjectFacts | null {
  return openProject(value) ? (value as OpenProjectFacts) : null;
}

/** The facts of an update_harness.snapshot reply, or null for any other shape. */
export function parseUpdateHarness(value: unknown): UpdateHarnessFacts | null {
  return updateHarness(value) ? (value as UpdateHarnessFacts) : null;
}

/** The file diff of an update_harness.diff reply, or null for any other shape. */
export function parseUpdateDiff(value: unknown): UpdateDiff | null {
  return updateDiff(value) ? (value as UpdateDiff) : null;
}

const wizardRequired: Record<string, Check> = {
  group: string,
  file: (value) => (CONFIG_NAMES as readonly unknown[]).includes(value),
  path: list(string),
  label: string,
  type: string,
  choices: list((value) => ["string", "number", "boolean"].includes(typeof value)),
  default: () => true,
  minimum: (value) => value === null || typeof value === "number",
  description: string,
};
const wizardOptional: Record<string, Check> = {
  item_type: nullable(string),
  maximum: (value) => value === null || typeof value === "number",
  recommendation: nullable(exact({ value: () => true, reason: string })),
};
/** A parameter as an older server sends it (without item_type, maximum or recommendation) or as the current one does. */
const wizardParam: Check = (value) =>
  isObject(value) &&
  Object.entries(wizardRequired).every(([key, check]) => Object.hasOwn(value, key) && check(value[key])) &&
  Object.keys(value).every(
    (key) => Object.hasOwn(wizardRequired, key) || (Object.hasOwn(wizardOptional, key) && wizardOptional[key]!(value[key])),
  );
const configVersion = exact({
  id: string,
  created_at: string,
  description: string,
  files: strings,
  package_version: string,
  problem: string,
});
const selectedVersion = exact({
  id: string,
  error: string,
  files: (value) =>
    isObject(value) && Object.entries(value).every(([name, file]) => (CONFIG_NAMES as readonly string[]).includes(name) && configFile(file)),
});

const hookPolicy = exact({
  path: string,
  exists: flag,
  schema: nullable(count),
  profile: nullable(string),
  escalations: count,
  critical_guards: count,
  hooks: count,
  sha256: string,
  error: string,
});
const standardsSchema = exact({
  languages: strings,
  technologies: strings,
  scale_profiles: strings,
  architectures: strings,
  custom_technology_pattern: string,
});
const standardsFacts = exact({
  path: string,
  exists: flag,
  sha256: string,
  document: (value) => isObject(value),
  problems: strings,
  index_exists: flag,
  schema: standardsSchema,
});
const adapterCli = exact({ path: string, cli: nullable(string), found: nullable(flag) });

/** The facts of a configuration.snapshot reply, or null for any other shape. */
export function parseConfiguration(value: unknown): ConfigurationFacts | null {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return null;
  const { wizard, versions, version, hook_policy, standards, adapter_cli, ...facts } = value as Record<string, unknown>;
  if (!configuration(facts)) return null;
  if (wizard !== undefined && wizard !== null && !list(wizardParam)(wizard)) return null;
  if (versions !== undefined && !list(configVersion)(versions)) return null;
  if (version !== undefined && !selectedVersion(version)) return null;
  if (hook_policy !== undefined && !hookPolicy(hook_policy)) return null;
  if (standards !== undefined && !standardsFacts(standards)) return null;
  if (adapter_cli !== undefined && !list(adapterCli)(adapter_cli)) return null;
  const extra = Object.fromEntries(Object.entries({ wizard, versions, version, hook_policy, standards, adapter_cli }).filter(([, item]) => item !== undefined));
  return { ...facts, ...extra } as unknown as ConfigurationFacts;
}

/** The guide of a help.snapshot reply, or null for any other shape. */
export function parseHelp(value: unknown): HelpSections | null {
  return help(value) ? (value as HelpSections) : null;
}

/** The drift report fields that list files (update_harness_snapshot.DIFF_FIELDS). */
export const DIFF_FIELDS = [
  "conflict",
  "package_changed",
  "added",
  "missing",
  "retired",
  "local_changed",
  "seed_differing",
] as const;

/** Every file the drift report lists in `DIFF_FIELDS` (`diff_paths`): the only files the server
    answers an update_harness.diff for. A bare counter names no file. */
export function diffPaths(drift: Record<string, unknown> | null): Set<string> {
  const found = new Set<string>();
  for (const field of DIFF_FIELDS) {
    const value = drift?.[field];
    if (Array.isArray(value)) for (const item of value) if (typeof item === "string") found.add(item);
  }
  return found;
}
