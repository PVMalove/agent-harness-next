/* The facts of «Настройки» v4 as the tabs read them: the JSON outline of the parameter catalog,
   the key policies of the overview, the parameter values of the draft, the adapter names and the
   lines of a JSON document with the lines a draft changed. Nothing here writes. */
import type { ConfigName, ConfigurationFacts, JsonObject, WizardParam } from "../ws/projectScreens";
import type { ConfigurationDraft } from "./draft";
import { valueAt } from "./draft";

export type Tone = "ok" | "warn" | "err" | "idle";

export const keyOf = (param: WizardParam) => `${param.file}:${param.path.join(".")}`;
export const leafOf = (param: WizardParam) => param.path[param.path.length - 1] ?? "";

/** A value as the page shows it: a string as is, anything else as JSON, an absent one as "—". */
export const shown = (value: unknown) => (value === undefined || value === null ? "—" : typeof value === "string" ? value : JSON.stringify(value));

/** The value of a parameter in its served (masked) document; undefined when absent. */
export function servedValue(facts: ConfigurationFacts, param: WizardParam): unknown {
  return valueAt(facts.files[param.file].document, param.path);
}

/** The value of a parameter in the draft; the served one while the file's draft is broken. */
export function draftValue(facts: ConfigurationFacts, draft: ConfigurationDraft, param: WizardParam): unknown {
  const document = draft.document(param.file);
  return document === null ? servedValue(facts, param) : valueAt(document, param.path);
}

/** One node of the JSON outline: the root keys of a file (`$.`) or one of its objects (`{}`). */
export interface TreeNode {
  id: string;
  file: ConfigName;
  kind: "root" | "object";
  label: string;
  /** `$ (root)` or `$.<object>`. */
  path: string;
  params: WizardParam[];
}

export interface TreeFile {
  file: ConfigName;
  nodes: TreeNode[];
}

/** The order of the outline: the orchestration policies first, as in the mockup. */
const FILE_ORDER: readonly ConfigName[] = ["orchestration.json", "project.json"];

/** The JSON outline of the catalog: per file its root keys, then each object a parameter lies in,
    in catalog order. */
export function outline(params: readonly WizardParam[]): TreeFile[] {
  return FILE_ORDER.map((file) => {
    const nodes: TreeNode[] = [];
    for (const param of params.filter((item) => item.file === file)) {
      const object = param.path.length > 1 ? param.path[0]! : null;
      const id = `${file}:${object ?? "$"}`;
      let node = nodes.find((item) => item.id === id);
      if (!node) {
        node = object === null
          ? { id, file, kind: "root", label: "корневые ключи", path: "$ (root)", params: [] }
          : { id, file, kind: "object", label: object, path: `$.${object}`, params: [] };
        if (object === null) nodes.unshift(node);
        else nodes.push(node);
      }
      node.params.push(param);
    }
    return { file, nodes };
  }).filter((item) => item.nodes.length > 0);
}

/** The policies the overview shows, by file path, in the mockup's order; absent ones are skipped. */
const KEY_POLICIES = [
  "orchestration.json:approval_policy",
  "orchestration.json:human_approval_gate",
  "orchestration.json:concurrency_budget",
  "orchestration.json:worker_attestation_required",
  "orchestration.json:retry_policy.max_developer_retries",
  "orchestration.json:execution_policy.qa_lease_seconds",
  "orchestration.json:attention_policy.stale_dispatch_seconds",
  "project.json:branch_pattern",
];

export function keyPolicies(params: readonly WizardParam[]): WizardParam[] {
  return KEY_POLICIES.map((key) => params.find((param) => keyOf(param) === key)).filter((param): param is WizardParam => param !== undefined);
}

/** The display name of the shipped adapters; another adapter is named by its file stem. */
const ADAPTER_NAMES: Readonly<Record<string, string>> = {
  claude_worker: "Claude Code",
  codex_worker: "Codex CLI",
  gemini_worker: "Gemini CLI",
  antigravity_worker: "Antigravity CLI",
  worker_write_probe: "Worker Write Probe",
};

export function adapterStem(path: string): string {
  const name = path.split("/").pop() ?? path;
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(0, dot) : name;
}

export const adapterTitle = (path: string) => ADAPTER_NAMES[adapterStem(path)] ?? adapterStem(path);

export interface JsonLine {
  text: string;
  /** The line is not in the served document: the draft added or changed it. */
  changed: boolean;
  /** The key of the line, if it holds one. */
  key: string | null;
}

/** The lines of `document` pretty-printed; a line that `base` does not hold as often is changed. */
export function jsonLines(document: unknown, base: unknown = document): JsonLine[] {
  const pool = new Map<string, number>();
  for (const line of JSON.stringify(base, null, 2).split("\n")) pool.set(line, (pool.get(line) ?? 0) + 1);
  return JSON.stringify(document, null, 2).split("\n").map((text) => {
    const left = pool.get(text) ?? 0;
    if (left > 0) pool.set(text, left - 1);
    const key = /^\s*"((?:[^"\\]|\\.)*)":/.exec(text)?.[1] ?? null;
    return { text, changed: left === 0, key };
  });
}

/** Whether a served document still holds a masked secret anywhere. */
export function holdsSecret(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(holdsSecret);
  if (value !== null && typeof value === "object") return Object.values(value as JsonObject).some(holdsSecret);
  return value === "••••••";
}

/** A file's state word and tone: valid, the default document of a missing file, or an error. */
export function fileState(facts: ConfigurationFacts, name: ConfigName): readonly [string, Tone] {
  const file = facts.files[name];
  if (file.error) return ["ошибка", "err"];
  return file.exists ? ["valid", "ok"] : ["нет файла", "warn"];
}

/** The parameters of a node in the order of the served file: the keys the file holds come as it
    lists them, the keys it lacks follow in catalog order. */
export function inFileOrder(facts: ConfigurationFacts, params: readonly WizardParam[]): WizardParam[] {
  const position = new Map<string, Map<string, number>>();
  const index = (file: ConfigName) => {
    let found = position.get(file);
    if (!found) {
      found = new Map<string, number>();
      const walk = (value: unknown, path: string[]) => {
        if (value === null || typeof value !== "object" || Array.isArray(value)) return;
        for (const [key, child] of Object.entries(value as JsonObject)) {
          found!.set([...path, key].join("."), found!.size);
          walk(child, [...path, key]);
        }
      };
      walk(facts.files[file].document, []);
      position.set(file, found);
    }
    return found;
  };
  const rank = (param: WizardParam) => index(param.file).get(param.path.join(".")) ?? Number.MAX_SAFE_INTEGER;
  return params.map((param, order) => ({ param, order })).sort((a, b) => rank(a.param) - rank(b.param) || a.order - b.order).map((item) => item.param);
}
