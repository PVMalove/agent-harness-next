/* The context_package.map reply: the repo map one Context Package of a batch recorded, for
   «Ход работы» → «Repo Map» and the «По задаче» mode of Repo Map. The shape follows
   harness/console/kernel/context_map.py by hand. The step of a file is its distance from the
   starting files over the recorded symbol graph; `outside` lists the neighbours beyond the graph
   depth. Every `via` names the kind and confidence of its edge; a reference of a package before
   schema version 5 is `name-ref`/`unknown`. A version 5 package also records the files the map
   left out (`excluded`, `selection`), the graph depth and the memory budget; for an older one they
   are empty or null. A package recorded since the Repo Map names its reasons also records the
   Repo Map's own tokens and the package budget. `general` compares the task map with the general map (built without seeds)
   of the same commit, or is null. Ticket seeds are not recorded. */
import { count, exact, flag, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

/** changed, required, preflight, neighbour, other (starting files) and memory (pointers). */
export type SeedSource = "changed" | "required" | "preflight" | "neighbour" | "other" | "memory";
export type GraphEdge = "imports" | "imported_by" | "references" | "referenced_by";
/** Repo Map edge kinds; `name-ref` is a reference whose kind the package did not record. */
export type EdgeKind = "import" | "unique-name-ref" | "ambiguous-name-ref" | "name-ref";
export type EdgeConfidence = "high" | "medium" | "low" | "unknown";
/** As the Repo Map named it: `budget`, the file did not fit its token budget; `unreachable`, no
    edge reaches it from the seeds. `no-path`: the file is in the Repo Map, but no edge reaches it
    from the starting files within the graph depth of the package. */
export type ExclusionReason = "budget" | "unreachable" | "no-path";
/** The one Russian label of each reason, the i18n key of both Repo Map views, and the
    `MapSelection` count of it. */
export const EXCLUSIONS: readonly [reason: ExclusionReason, label: string, count: "budget_excluded" | "unreachable" | "no_path"][] = [
  ["budget", "не хватило бюджета токенов", "budget_excluded"],
  ["unreachable", "нет пути от seeds", "unreachable"],
  ["no-path", "вне графа пакета", "no_path"],
];
export const exclusionLabel = (reason: ExclusionReason): string => EXCLUSIONS.find(([item]) => item === reason)![1];

export interface GraphVia {
  /** The file one step closer to the seeds. */
  path: string;
  /** The list of that file that names this one. */
  edge: GraphEdge;
  kind: EdgeKind;
  confidence: EdgeConfidence;
}

/** Exact counts of a version 5 package; a count it did not record is null. */
export interface MapSelection {
  /** Tracked files the Repo Map policy allows, and tracked files it excludes (never named). */
  policy_allowed: number | null;
  policy_excluded: number | null;
  /** Files of the Repo Map, and of them the files of the recorded graph (the task map). */
  repo_map_files: number | null;
  included: number | null;
  /** Files left out per `ExclusionReason`: `budget`, `unreachable` and `no-path`; the first two
      are null for a package recorded before the Repo Map named its reasons. */
  budget_excluded: number | null;
  unreachable: number | null;
  no_path: number | null;
  /** `excluded` names at most 200 files. */
  excluded_truncated: boolean;
}

/** The task map against the general map of the same commit; paths at most 100 per side. */
export interface GeneralComparison {
  commit: string;
  tier: string;
  /** When the general map entry was cached (UTC, ISO 8601). */
  built_at: string | null;
  files: number;
  tokens: number;
  both: number;
  task_only: number;
  general_only: number;
  task_only_paths: string[];
  general_only_paths: string[];
  paths_truncated: boolean;
}

export interface MapFile {
  path: string;
  /** The seed source of a starting file; null past step 0. */
  seed: Exclude<SeedSource, "memory"> | null;
  /** The reason the Context Package recorded for a starting file. */
  reason: string | null;
  via: GraphVia | null;
}

export interface MapStep {
  /** 0 for the starting files; -1 for a recorded node the walk never reaches. */
  step: number;
  files: MapFile[];
}

/** A memory pointer as the package recorded it; the fields are the package's, unchecked. */
export interface MemoryPointer {
  path: unknown;
  source_type: unknown;
  title: unknown;
  inclusion_reason: unknown;
}

export interface ContextMap {
  batch_id: string | null;
  /** The dispatch the package was selected for; null for the newest package of the batch. */
  dispatch_id: string | null;
  role: string | null;
  context_package_id: string | null;
  base_commit: string | null;
  candidate_commit: string | null;
  created_at: string | null;
  schema_version: unknown;
  tier: string | null;
  parser: string | null;
  degradation_reason: string | null;
  seeds: Partial<Record<SeedSource, number>>;
  steps: MapStep[];
  /** At most 200; `outside_truncated` when more were found. */
  outside: { path: string; via: GraphVia }[];
  outside_truncated: boolean;
  /** Distinct recorded edges by confidence. */
  edge_confidence: Record<EdgeConfidence, number>;
  selection: MapSelection | null;
  excluded: { path: string; reason: ExclusionReason }[];
  general: GeneralComparison | null;
  related_tests: string[];
  memory: { status: string | null; diagnostic: string | null; pointers: MemoryPointer[] };
  budgets: {
    /** The Repo Map's own estimate against the batch's pinned `repo_map_policy.max_tokens`. */
    repo_map_max_tokens: number | null;
    repo_map_tokens: number | null;
    /** The package budget the symbol graph (`map_tokens`) is measured against. */
    package_max_tokens: number | null;
    /** Estimates of the recorded symbol graph and of the memory section. */
    map_tokens: number;
    memory_tokens: number;
    package_tokens: unknown;
    package_bytes: unknown;
    /** Recorded by a version 5 package; null before. */
    symbol_graph_depth: number | null;
    memory_max_tokens: number | null;
  };
}

const EDGES: readonly unknown[] = ["imports", "imported_by", "references", "referenced_by"];
const KINDS: readonly unknown[] = ["import", "unique-name-ref", "ambiguous-name-ref", "name-ref"];
const CONFIDENCES: readonly unknown[] = ["high", "medium", "low", "unknown"];
const REASONS: readonly unknown[] = EXCLUSIONS.map(([reason]) => reason);
const SEEDS: readonly unknown[] = ["changed", "required", "preflight", "neighbour", "other"];
const integer: Check = (value) => Number.isSafeInteger(value);
const any: Check = () => true;
const via = exact({
  path: string,
  edge: (value) => EDGES.includes(value),
  kind: (value) => KINDS.includes(value),
  confidence: (value) => CONFIDENCES.includes(value),
});
const maybeCount = nullable(count);

const snapshot = exact({
  batch_id: nullable(string),
  dispatch_id: nullable(string),
  role: nullable(string),
  context_package_id: nullable(string),
  base_commit: nullable(string),
  candidate_commit: nullable(string),
  created_at: nullable(string),
  schema_version: any,
  tier: nullable(string),
  parser: nullable(string),
  degradation_reason: nullable(string),
  seeds: (value) =>
    isObject(value) && Object.entries(value).every(([key, item]) => (SEEDS.includes(key) || key === "memory") && count(item)),
  steps: list(
    exact({
      step: integer,
      files: list(
        exact({
          path: string,
          seed: (value) => value === null || SEEDS.includes(value),
          reason: nullable(string),
          via: nullable(via),
        }),
      ),
    }),
  ),
  outside: list(exact({ path: string, via })),
  outside_truncated: flag,
  edge_confidence: exact({ high: count, medium: count, low: count, unknown: count }),
  selection: nullable(
    exact({
      policy_allowed: maybeCount,
      policy_excluded: maybeCount,
      repo_map_files: maybeCount,
      included: maybeCount,
      budget_excluded: maybeCount,
      unreachable: maybeCount,
      no_path: maybeCount,
      excluded_truncated: flag,
    }),
  ),
  excluded: list(exact({ path: string, reason: (value) => REASONS.includes(value) })),
  general: nullable(
    exact({
      commit: string,
      tier: string,
      built_at: nullable(string),
      files: count,
      tokens: count,
      both: count,
      task_only: count,
      general_only: count,
      task_only_paths: list(string),
      general_only_paths: list(string),
      paths_truncated: flag,
    }),
  ),
  related_tests: list(string),
  memory: exact({
    status: nullable(string),
    diagnostic: nullable(string),
    pointers: list(exact({ path: any, source_type: any, title: any, inclusion_reason: any })),
  }),
  budgets: exact({
    repo_map_max_tokens: nullable(count),
    repo_map_tokens: maybeCount,
    package_max_tokens: maybeCount,
    map_tokens: count,
    memory_tokens: count,
    package_tokens: any,
    package_bytes: any,
    symbol_graph_depth: maybeCount,
    memory_max_tokens: maybeCount,
  }),
});

/** The facts of a context_package.map reply, or null for any other shape. */
export function parseContextMap(value: unknown): ContextMap | null {
  return snapshot(value) ? (value as ContextMap) : null;
}
