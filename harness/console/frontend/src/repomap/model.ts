/* What the Repo Map screen derives from its two sources: the general map of HEAD
   (repo_map.snapshot) and the task map of a Context Package (context_package.map). Pure
   functions over the parsed replies; the components only lay them out and translate. */
import { exclusionLabel } from "../ws/contextMap";
import type { ContextMap, EdgeConfidence, EdgeKind, GraphVia, SeedSource } from "../ws/contextMap";
import type { MapEdge, MapFile, RepoMap, RepoMapFacts } from "../ws/repoMap";

export type Tone = "ok" | "warn" | "err" | "idle";

export const fileName = (path: string): string => path.slice(path.lastIndexOf("/") + 1) || path;
export const dirOf = (path: string): string => (path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : "./");

const LANGUAGES: Readonly<Record<string, string>> = {
  py: "python", pyi: "python", ts: "typescript", tsx: "typescript", js: "javascript", jsx: "javascript",
  mjs: "javascript", rs: "rust", go: "go", java: "java", kt: "kotlin", rb: "ruby", cs: "c#",
  c: "c", h: "c", cpp: "c++", hpp: "c++", md: "markdown", json: "json", toml: "toml", yaml: "yaml",
  yml: "yaml", sh: "shell", css: "css", html: "html", sql: "sql",
};
/** The language of a path by its extension, or null for an unknown one. */
export function languageOf(path: string): string | null {
  const name = fileName(path);
  const dot = name.lastIndexOf(".");
  return dot > 0 ? (LANGUAGES[name.slice(dot + 1).toLowerCase()] ?? null) : null;
}
/** A document rather than code: its row gets the page glyph. */
export const isDocument = (path: string): boolean => ["markdown", "json", "toml", "yaml"].includes(languageOf(path) ?? "");

/** The tone of an edge: an import is sure, a unique name reference likely, the rest a guess. */
export const confidenceTone = (confidence: EdgeConfidence | string): Tone =>
  confidence === "high" ? "ok" : confidence === "medium" ? "warn" : "idle";
export const parserTone = (status: string | undefined): Tone =>
  status === undefined ? "idle" : status === "ok" ? "ok" : status === "too_large" ? "warn" : "err";

/** The short name of an edge kind the rows show. */
export const KIND_SHORT: Readonly<Record<EdgeKind, string>> = {
  import: "import",
  "unique-name-ref": "name-ref",
  "ambiguous-name-ref": "ambig",
  "name-ref": "name-ref",
};

export interface Hub { path: string; incoming: number }

/** Files by their distinct incoming files, most first, then by path: the TUI's hub order. Every
    file of the map is listed, a file nobody references with 0. */
export function hubs(map: RepoMap): Hub[] {
  const sources = new Map<string, Set<string>>();
  for (const file of map.files) sources.set(file.path, new Set());
  for (const edge of map.edges) {
    if (edge.source === edge.target) continue;
    const found = sources.get(edge.target) ?? new Set<string>();
    found.add(edge.source);
    sources.set(edge.target, found);
  }
  return [...sources]
    .map(([path, set]) => ({ path, incoming: set.size }))
    .sort((a, b) => b.incoming - a.incoming || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
}

export function relations(map: RepoMap, path: string): { out: MapEdge[]; in: MapEdge[] } {
  return { out: map.edges.filter((e) => e.source === path), in: map.edges.filter((e) => e.target === path) };
}

export function countBy<T>(items: readonly T[], key: (item: T) => string): [string, number][] {
  const counts = new Map<string, number>();
  for (const item of items) counts.set(key(item), (counts.get(key(item)) ?? 0) + 1);
  return [...counts];
}

/** The short label of a seed source on the Seeds tile, and its tone. */
export const SEED_SOURCES: readonly [SeedSource, string, Tone][] = [
  ["changed", "batch", "ok"],
  ["required", "бриф", "ok"],
  ["preflight", "preflight", "ok"],
  ["neighbour", "сосед", "warn"],
  ["other", "другое", "warn"],
  ["memory", "RAG", "idle"],
];
/** Why a starting file is a seed, in words. */
export const SEED_WHY: Readonly<Record<Exclude<SeedSource, "memory">, string>> = {
  changed: "изменён в batch",
  required: "required_paths брифа",
  preflight: "preflight",
  neighbour: "сосед",
  other: "другое",
};

/** One row of the task map list: `why` is a Russian source text with its values. */
export interface TaskRow {
  path: string;
  /** The position of an included file, null for a file left out. */
  no: number | null;
  step: number | null;
  why: { text: string; values?: Record<string, string> };
  cut: boolean;
  utilityScore: number | null;
}
export interface TaskGroup { key: string; label: { text: string; values?: Record<string, string> }; rows: TaskRow[] }

/** «import ← a.py · high»: the edge kind, the direction from the file one step closer to the
    seeds and the edge confidence. */
export function viaWhy(via: GraphVia): TaskRow["why"] {
  const arrow = via.edge === "imports" || via.edge === "references" ? "←" : "→";
  return { text: "{kind} {arrow} {file} · {confidence}", values: { kind: KIND_SHORT[via.kind], arrow, file: fileName(via.path), confidence: via.confidence } };
}

/** The task map in the order of the walk: seeds (step 0), then each graph step, then the files
    the package left out (budget, no path from the seeds, outside the package graph, beyond the
    graph depth). */
export function taskGroups(task: ContextMap): TaskGroup[] {
  const groups: TaskGroup[] = [];
  let no = 0;
  const steps = [...task.steps].filter((s) => s.step >= 0 && s.files.length).sort((a, b) => a.step - b.step);
  for (const step of steps) {
    const label = step.step === 0 ? { text: "Seeds · шаг 0" }
      : step.step === 1 ? { text: "1 шаг по графу" }
      : { text: "{count} шага по графу", values: { count: String(step.step) } };
    groups.push({
      key: `step-${step.step}`,
      label,
      rows: step.files.map((file) => ({
        path: file.path,
        no: ++no,
        step: step.step,
        why: file.via ? viaWhy(file.via) : file.seed ? { text: "seed · {why}", values: { why: SEED_WHY[file.seed] } } : { text: "seed" },
        cut: false,
        utilityScore: typeof file.utility_score === "number" ? file.utility_score : null,
      })),
    });
  }
  const cut: TaskRow[] = [
    ...task.excluded.map((item) => ({ path: item.path, no: null, step: null, cut: true, utilityScore: null,
      why: { text: exclusionLabel(item.reason) } })),
    ...task.steps.filter((s) => s.step < 0).flatMap((s) => s.files).map((file) => ({ path: file.path, no: null, step: null, cut: true, utilityScore: null,
      why: { text: "нет пути от seeds" } })),
    ...task.outside.map((item) => ({ path: item.path, no: null, step: null, cut: true, utilityScore: null,
      why: { text: "за глубиной графа · {via}", values: { via: fileName(item.via.path) } } })),
  ];
  const seen = new Set(groups.flatMap((g) => g.rows.map((r) => r.path)));
  const unique = cut.filter((row) => !seen.has(row.path) && (seen.add(row.path), true));
  if (unique.length) groups.push({ key: "cut", label: { text: "Не вошли в карту" }, rows: unique });
  return groups;
}

/** Where a file stands in the task map: its step and reason, or why it is outside. */
export function taskPlace(groups: readonly TaskGroup[], path: string): TaskRow | null {
  for (const group of groups) {
    const row = group.rows.find((r) => r.path === path);
    if (row) return row;
  }
  return null;
}

/** Files of the task map (every step from 0), and the counts of each step. */
export function taskFiles(task: ContextMap): number { return task.steps.filter((s) => s.step >= 0).reduce((n, s) => n + s.files.length, 0); }
export function stepCounts(task: ContextMap): [number, number][] {
  return task.steps.filter((s) => s.step >= 0 && s.files.length).sort((a, b) => a.step - b.step).map((s) => [s.step, s.files.length]);
}
/** The files the package left out: the exact counts of every reason when recorded; else, as for a
    package whose budget and unreachable counts are unknown, the policy-allowed files outside the
    task map; else (before schema version 5) the list. */
export function outsideCount(task: ContextMap): number {
  const s = task.selection;
  if (s && s.budget_excluded !== null && s.unreachable !== null && s.no_path !== null) return s.budget_excluded + s.unreachable + s.no_path;
  if (s && s.policy_allowed !== null && s.included !== null) return s.policy_allowed - s.included;
  return task.excluded.length;
}

/** A share in percent for a bar, never below 2% for a non-zero value. */
/** The kernel's symbol kinds and coverage describe `map` only when they name its commit: HEAD's
    map, else the stale one; a map built here for HEAD has none until the next snapshot. */
export const derivedFor = (facts: RepoMapFacts, map: RepoMap | null): boolean =>
  map !== null && facts.derived_commit === map.commit;

export const share = (value: number, total: number): number =>
  total > 0 ? Math.max(value > 0 ? 2 : 0, Math.min(100, (value / total) * 100)) : 0;

export type SyntaxClass = "kw" | "fn" | "cls" | "arg" | "op" | "txt";
const KEYWORDS = new Set([
  "def", "class", "async", "await", "from", "import", "return", "function", "fn", "pub", "impl", "struct", "enum",
  "trait", "interface", "type", "export", "const", "let", "var", "func", "package", "static", "public", "private",
  "protected", "abstract", "final", "extends", "implements", "self", "mod", "use", "where", "default",
]);
const DECLARES_TYPE = new Set(["class", "struct", "enum", "trait", "interface", "type", "impl"]);

/** A signature split into coloured tokens: keywords, the declared name, its arguments and the
    punctuation. Indentation stays in the first token. */
export function highlight(signature: string): { cls: SyntaxClass; text: string }[] {
  const tokens: { cls: SyntaxClass; text: string }[] = [];
  let depth = 0;
  let next: SyntaxClass | null = null;
  for (const part of signature.split(/(\s+|[()[\]{}<>:,=*.\->]+)/).filter((p) => p !== "")) {
    if (/^\s+$/.test(part)) tokens.push({ cls: "txt", text: part });
    else if (/^[()[\]{}<>:,=*.\->]+$/.test(part)) {
      for (const char of part) {
        if (char === "(") depth += 1;
        if (char === ")") depth = Math.max(0, depth - 1);
      }
      tokens.push({ cls: "op", text: part });
    } else if (depth > 0) tokens.push({ cls: "arg", text: part });
    else if (KEYWORDS.has(part)) {
      tokens.push({ cls: "kw", text: part });
      if (part !== "async" && part !== "pub" && part !== "export") next = DECLARES_TYPE.has(part) ? "cls" : "fn";
    } else {
      tokens.push({ cls: next ?? (/^[A-Z]/.test(part) ? "cls" : "txt"), text: part });
      next = null;
    }
  }
  return tokens;
}

/** The file of the general map with that path, or a bare row for a task file the map lacks. */
export function fileOf(map: RepoMap | null, path: string): MapFile | null {
  return map?.files.find((f) => f.path === path) ?? null;
}

/** «12 с назад», «3 мин назад»: the age of a timestamp, or null for an unreadable one. */
export function ago(at: string | null | undefined, now: number = Date.now()): { text: string; values: Record<string, string> } | null {
  if (!at) return null;
  const time = Date.parse(at);
  if (Number.isNaN(time)) return null;
  return agoSeconds(Math.max(0, (now - time) / 1000));
}
export function agoSeconds(seconds: number): { text: string; values: Record<string, string> } {
  const count = (n: number) => ({ count: String(Math.floor(n)) });
  if (seconds < 60) return { text: "{count} с назад", values: count(seconds) };
  if (seconds < 3600) return { text: "{count} мин назад", values: count(seconds / 60) };
  if (seconds < 86400) return { text: "{count} ч назад", values: count(seconds / 3600) };
  return { text: "{count} дн назад", values: count(seconds / 86400) };
}

/** The three zones of the dependency graph: entry points (more outgoing than incoming files),
    the core (files referenced at least as much as they reference) and files with parser errors or
    documents; at most `limit` nodes a zone,
    the most connected first. */
export interface GraphNode { path: string; zone: 0 | 1 | 2; incoming: number; outgoing: number; status: string | undefined }
export function graphNodes(map: RepoMap, limit = 4): GraphNode[] {
  const incoming = new Map(hubs(map).map((h) => [h.path, h.incoming]));
  const outgoing = new Map<string, Set<string>>();
  for (const edge of map.edges) {
    if (edge.source === edge.target) continue;
    const set = outgoing.get(edge.source) ?? new Set<string>();
    set.add(edge.target);
    outgoing.set(edge.source, set);
  }
  const nodes = map.files.map((file): GraphNode => {
    const into = incoming.get(file.path) ?? 0;
    const out = outgoing.get(file.path)?.size ?? 0;
    const broken = file.parser_status !== undefined && file.parser_status !== "ok";
    // An entry point references more files than reference it; the core is referenced at least as
    // much as it references.
    const zone: GraphNode["zone"] = broken || isDocument(file.path) ? 2 : into > 0 && into >= out ? 1 : 0;
    return { path: file.path, zone, incoming: into, outgoing: out, status: file.parser_status };
  });
  const weight = (n: GraphNode) => n.incoming * 2 + n.outgoing;
  return ([0, 1, 2] as const).flatMap((zone) =>
    nodes.filter((n) => n.zone === zone && (zone === 2 || n.incoming + n.outgoing > 0))
      .sort((a, b) => weight(b) - weight(a) || (a.path < b.path ? -1 : 1)).slice(0, limit));
}
