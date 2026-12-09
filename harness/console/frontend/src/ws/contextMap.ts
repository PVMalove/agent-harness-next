/* The context_package.map reply: the repo map one Context Package of a batch recorded, for
   «Ход работы» → «Repo Map» and the «По задаче» mode of Repo Map. The shape follows
   harness/console/kernel/context_map.py by hand. The step of a file is its distance from the
   starting files over the recorded symbol graph; `outside` lists the neighbours beyond the graph
   depth. The package does not record edge confidence, the files the Repo Map left out for its
   budget or policy, ticket seeds or the memory budget, so the reply has none of them. */
import { count, exact, flag, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

/** changed, required, preflight, neighbour, other (starting files) and memory (pointers). */
export type SeedSource = "changed" | "required" | "preflight" | "neighbour" | "other" | "memory";
export type GraphEdge = "imports" | "imported_by" | "references" | "referenced_by";

export interface GraphVia {
  /** The file one step closer to the seeds. */
  path: string;
  /** The list of that file that names this one. */
  edge: GraphEdge;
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
  related_tests: string[];
  memory: { status: string | null; diagnostic: string | null; pointers: MemoryPointer[] };
  budgets: {
    /** The batch's pinned `repo_map_policy.max_tokens`. */
    repo_map_max_tokens: number | null;
    /** Estimates of the recorded symbol graph and of the memory section. */
    map_tokens: number;
    memory_tokens: number;
    package_tokens: unknown;
    package_bytes: unknown;
  };
}

const EDGES: readonly unknown[] = ["imports", "imported_by", "references", "referenced_by"];
const SEEDS: readonly unknown[] = ["changed", "required", "preflight", "neighbour", "other"];
const integer: Check = (value) => Number.isSafeInteger(value);
const any: Check = () => true;
const via = exact({ path: string, edge: (value) => EDGES.includes(value) });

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
  related_tests: list(string),
  memory: exact({
    status: nullable(string),
    diagnostic: nullable(string),
    pointers: list(exact({ path: any, source_type: any, title: any, inclusion_reason: any })),
  }),
  budgets: exact({
    repo_map_max_tokens: nullable(count),
    map_tokens: count,
    memory_tokens: count,
    package_tokens: any,
    package_bytes: any,
  }),
});

/** The facts of a context_package.map reply, or null for any other shape. */
export function parseContextMap(value: unknown): ContextMap | null {
  return snapshot(value) ? (value as ContextMap) : null;
}
