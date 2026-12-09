/* What the Harness page derives from harness.overview, harness.maintenance and the job catalog:
   the attention signals, the command categories of the catalog, the colour of a cleanup category
   and the project-relative form of a path. Every value comes from those replies. */
import type { CommandDescriptor } from "../ws/jobs";
import type { HarnessOverview } from "../ws/screens";

export type Tone = "ok" | "warn" | "err" | "idle";
type Translate = (text: string, values?: Record<string, string | number>) => string;

/** Where an attention signal leads: a catalog command, another screen or a tab of this page. */
export type Go = { kind: "command"; id: string } | { kind: "href"; route: string } | { kind: "tab"; tab: "infra" };

export interface Signal {
  key: string;
  title: string;
  text: string;
  tone: Tone;
  go: Go;
  label: string;
}

/** The signals of harness.overview: drift of the package files, a newer package and every
    adapter that is not current. */
export function signals(overview: HarnessOverview, t: Translate, word: (state: string) => string): Signal[] {
  const found: Signal[] = [];
  if (overview.drift !== "clean") {
    found.push({
      key: "drift",
      title: overview.drift_files === null ? t("Расхождение скиллов") : t("Расхождение скиллов · {count}", { count: overview.drift_files }),
      text: overview.drift === "missing" ? t("Нет lock-файла установки: дрейф не вычислен.") : t("Файлы пакета отличаются от установленных в проекте."),
      tone: "warn",
      go: { kind: "command", id: "diff" },
      label: "diff",
    });
  }
  if (overview.state.installed && overview.state.installed_version !== overview.package_version) {
    found.push({
      key: "version",
      title: t("Доступна версия {from} → {to}", { from: overview.state.installed_version, to: overview.package_version }),
      text: t("Установленный lock отстаёт от пакета харнесса."),
      tone: "warn",
      go: { kind: "href", route: "update-harness" },
      label: t("Обновить"),
    });
  }
  const adapters = overview.adapters ?? [];
  for (const item of overview.integrations ?? []) {
    if (item.status === "current") continue;
    const problem = adapters.find((adapter) => adapter.path === item.detail)?.problem;
    found.push({
      key: `adapter-${item.name}`,
      title: `${item.name} · ${word(item.status)}`,
      text: [item.detail, problem].filter(Boolean).join(" · ") || "—",
      tone: item.status === "missing" ? "err" : "warn",
      go: { kind: "tab", tab: "infra" },
      label: t("Адаптеры"),
    });
  }
  return found;
}

export type Category = "cleanup" | "skills" | "health" | "ledger" | "other";
export const CATEGORIES: readonly [Category, string][] = [
  ["cleanup", "Очистка"],
  ["skills", "Скиллы"],
  ["health", "Health"],
  ["ledger", "Ledger"],
  ["other", "Прочие"],
];
const SKILL_COMMANDS = new Set(["diff", "registry", "lock-project-skills", "list"]);

/** The catalog group of a harness command, by its id. */
export function category(id: string): Category {
  if (id.startsWith("cleanup") || id === "worktree-remove") return "cleanup";
  if (SKILL_COMMANDS.has(id)) return "skills";
  if (id.startsWith("health")) return "health";
  if (id.startsWith("ledger")) return "ledger";
  return "other";
}

/** The tone of a command's class: removal red, an external change amber, the rest green; a
    command the project cannot run is idle. */
export function commandTone(command: CommandDescriptor): Tone {
  if (!command.available) return "idle";
  if (command.reversibility === "reversible") return "ok";
  if (command.reversibility === "external-change") return "warn";
  return "err";
}

/** The server's class label without its leading symbol: the dot beside it carries the tone. */
export const classWord = (label: string): string => label.replace(/^[^\p{L}\p{N}]+/u, "");

const CATEGORY_TONES: Readonly<Record<string, string>> = {
  "runs/tests": "ok",
  "runs/qa": "warn",
  logs: "idle",
  cache: "err",
};

/** The dot hue of a cleanup category. */
export const categoryTone = (name: string): string => CATEGORY_TONES[name] ?? "idle";

/** `path` relative to the project that holds the plan's root (`<project>/.harness`). */
export function projectPath(path: string, root: string): string {
  const project = root.replace(/\/+$/, "").replace(/\/[^/]*$/, "");
  return project && path.startsWith(`${project}/`) ? path.slice(project.length + 1) : path;
}
