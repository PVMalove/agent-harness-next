/* The context_package.map reply: the repo map one Context Package of a batch recorded, for
   «Ход работы» → «Repo Map» and the «По задаче» mode of Repo Map. Types are generated from
   harness/console/backend/api/payload_schemas.py via ws-schema.json into ./protocol.gen.ts.
   The step of a file is its distance from the starting files over the recorded symbol graph;
   `outside` lists the neighbours beyond the graph depth. Every `via` names the kind and
   confidence of its edge; a reference of a package before schema version 5 is
   `name-ref`/`unknown`. A version 5 package also records the files the map left out
   (`excluded`, `selection`), the graph depth and the memory budget; for an older one they
   are empty or null. `general` compares the task map with the general map (built without seeds)
   of the same commit, or is null. Ticket seeds are not recorded. */
import { count, exact, flag, isObject, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";
import type {
  ContextMapExcludedEntry,
  ContextMapFile,
  ContextMapGeneralComparison,
  ContextMapGraphVia,
  ContextMapMemoryPointer,
  ContextMapPayload,
  ContextMapSeeds,
  ContextMapSelection,
  ContextMapStep,
} from "./protocol.gen";

/** changed, required, preflight, neighbour, other (starting files) and memory (pointers). */
export type SeedSource = keyof ContextMapSeeds;
export type GraphEdge = ContextMapGraphVia["edge"];
/** Repo Map edge kinds; `name-ref` is a reference whose kind the package did not record. */
export type EdgeKind = ContextMapGraphVia["kind"];
export type EdgeConfidence = ContextMapGraphVia["confidence"];
/** As the Repo Map named it: `budget`, the file did not fit its token budget; `unreachable`, no
    edge reaches it from the seeds. `no-path`: the file is in the Repo Map, but no edge reaches it
    from the starting files within the graph depth of the package. */
export type ExclusionReason = ContextMapExcludedEntry["reason"];
/** The one Russian label of each reason, the i18n key of both Repo Map views, and the
    `MapSelection` count of it. */
export const EXCLUSIONS: readonly [reason: ExclusionReason, label: string, count: "budget_excluded" | "unreachable" | "no_path"][] = [
  ["budget", "не хватило бюджета токенов", "budget_excluded"],
  ["unreachable", "нет пути от seeds", "unreachable"],
  ["no-path", "вне графа пакета", "no_path"],
];
export const exclusionLabel = (reason: ExclusionReason): string => EXCLUSIONS.find(([item]) => item === reason)![1];

export type GraphVia = ContextMapGraphVia;
/** Exact counts of a version 5 package; a count it did not record is null. */
export type MapSelection = ContextMapSelection;
/** The task map against the general map of the same commit; paths at most 100 per side. */
export type GeneralComparison = ContextMapGeneralComparison;
export type MapFile = ContextMapFile;
export type MapStep = ContextMapStep;
/** A memory pointer as the package recorded it; the fields are the package's, unchecked. */
export type MemoryPointer = ContextMapMemoryPointer;
export type ContextMap = ContextMapPayload;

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
const utilityScore: Check = (value) =>
  value === undefined ||
  value === null ||
  (Number.isSafeInteger(value) && (value as number) >= 1 && (value as number) <= 10);
const mapFile: Check = (value) => {
  if (!isObject(value)) return false;
  const keys = Object.keys(value);
  const allowed = new Set(["path", "seed", "reason", "via", "utility_score"]);
  if (!keys.every((key) => allowed.has(key))) return false;
  return (
    Object.hasOwn(value, "path") &&
    string(value.path) &&
    Object.hasOwn(value, "seed") &&
    (value.seed === null || SEEDS.includes(value.seed)) &&
    Object.hasOwn(value, "reason") &&
    nullable(string)(value.reason) &&
    Object.hasOwn(value, "via") &&
    nullable(via)(value.via) &&
    utilityScore(value.utility_score)
  );
};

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
      files: list(mapFile),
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
