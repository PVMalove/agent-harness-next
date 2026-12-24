/* Wording of the Update Harness page (design v4 R3), ported from the pure renderers of
   harness/console/tui/screens/update_harness.py (`_MODE_CONSEQUENCES`, `_DIFF_KINDS`,
   `render_versions`, `version_verdict`, `_stop_warning`, `_plan_reasons`, `_plural`) with the mode
   titles, descriptions and file groups of the v4 mockup. Every version and counter is the
   server's; the Russian strings are the translation keys. */
import type { Language } from "../i18n";
import type { UpdateHarnessFacts } from "../ws/projectScreens";
import type { StoreFacts } from "../ws/types";
import { shellJoin } from "../project/format";

type Translate = (text: string) => string;
export type Tone = "ok" | "warn" | "fail" | "skipped";

export const SEED_MODE = "update-seed-selected";
export type UpdateMode = "update" | "update-force-managed" | typeof SEED_MODE;
export const MODES: readonly (readonly [UpdateMode, string])[] = [
  ["update", "Обычное"],
  ["update-force-managed", "С перезаписью управляемых"],
  [SEED_MODE, "Выбранные seed-файлы"],
];
export const MODE_CONSEQUENCES: Readonly<Record<UpdateMode, readonly [string, Tone | null]>> = {
  update: ["Локальные правки сохраняются. Остановится на конфликтах.", null],
  "update-force-managed": ["⚠ Заменит и конфликтные файлы версией пакета: ваши правки в них пропадут.", "warn"],
  [SEED_MODE]: ["Только отмеченные seed-файлы; остальное не меняется.", null],
};
/** The mode cards of the strip: (description, tag, dot). */
export const MODE_CARDS: Readonly<Record<UpdateMode, readonly [string, string, Dot]>> = {
  update: ["Локальные правки сохраняются; стоп на конфликтах.", "безопасно", "ok"],
  "update-force-managed": ["Заменит управляемые и конфликтные файлы версией пакета.", "перезапись", "err"],
  [SEED_MODE]: ["Обновит только отмеченные seed-файлы; остальное не трогает.", "выборочно", "warn"],
};
/** A status dot of the v4 «5% Точки»: idle is the grey dot. */
export type Dot = "ok" | "warn" | "err" | "idle";
export const TONE_DOT: Readonly<Record<Tone, Dot>> = { ok: "ok", warn: "warn", fail: "err", skipped: "idle" };
/** The group heading of each drift field in the file list. */
export const GROUP_LABELS: Readonly<Record<string, string>> = {
  conflict: "Конфликт",
  package_changed: "Обновятся",
  added: "Добавятся",
  missing: "Восстановятся",
  retired: "Удалятся",
  local_changed: "Ваши правки",
  seed_differing: "Seed-файлы",
};
/** The files the diff block lists: (field, tag, what happens to the file, tone). */
export const DIFF_KINDS: readonly (readonly [string, string, string, Tone])[] = [
  ["conflict", "конфликт", "Изменён и у вас, и в пакете: обычное обновление остановится, перезапись заменит файл версией пакета.", "fail"],
  ["package_changed", "обновится", "Файл будет заменён версией из пакета.", "ok"],
  ["added", "добавится", "Новый файл пакета: будет добавлен.", "ok"],
  ["missing", "восстановится", "Файла нет на диске: он будет восстановлен.", "warn"],
  ["retired", "удалится", "Файла больше нет в пакете: он будет удалён.", "warn"],
  ["local_changed", "ваши правки", "Ваши локальные правки: обычное обновление их сохранит.", "warn"],
  ["seed_differing", "seed", "Seed-файл отличается от шаблона: обновление его не трогает, пока не выбрана перезапись.", "warn"],
];

/** A drift field is a list of paths; a bare number is also accepted (`_count`). */
export function driftCount(value: unknown): number {
  if (Array.isArray(value)) return value.length;
  return Number.isSafeInteger(value) ? (value as number) : 0;
}

/** `count` with its noun: Russian one/few/many forms, English singular/plural (`_plural`). */
export function plural(language: Language, count: number, ru: readonly [string, string, string], en: readonly [string, string]): string {
  if (language === "en") return `${count} ${count === 1 ? en[0] : en[1]}`;
  const last = count % 10;
  const tens = count % 100;
  const form = last === 1 && tens !== 11 ? ru[0] : last >= 2 && last <= 4 && !(tens >= 12 && tens <= 14) ? ru[1] : ru[2];
  return `${count} ${form}`;
}
export const conflictsText = (count: number, language: Language) =>
  plural(language, count, ["конфликт", "конфликта", "конфликтов"], ["conflict", "conflicts"]);
export const filesText = (count: number, language: Language) =>
  plural(language, count, ["файл", "файла", "файлов"], ["file", "files"]);

export interface VersionsView {
  installed: boolean;
  /** Not installed: the two lines of why; installed: empty. */
  missing: string[];
  pairs: (readonly [string, string])[];
  verdict: { tone: Tone; text: string } | null;
  rows: (readonly [string, string])[];
}

/** Installed against available version with the verdict and the set (`render_versions`). */
export function renderVersions(facts: UpdateHarnessFacts, t: Translate): VersionsView {
  const state = facts.state;
  if (!state.installed) {
    return {
      installed: false,
      missing: [t("Харнесс не установлен: нет читаемого .harness/harness.lock"), t("Установите его через «Открыть проект».")],
      pairs: [],
      verdict: null,
      rows: [],
    };
  }
  const current = state.installed_version === facts.package_version;
  return {
    installed: true,
    missing: [],
    pairs: [
      [t("Установлено"), state.installed_version],
      [t("Доступно"), facts.package_version],
    ],
    verdict: current ? { tone: "ok", text: t("Версия актуальна") } : { tone: "warn", text: t("Доступно обновление") },
    rows: [
      [t("Состав"), state.capabilities.join(", ") || t("нет")],
      [t("Скиллов"), String(state.skills)],
      [t("Управляемых файлов"), String(state.managed_files)],
      [t("Lock обновлён"), state.updated_at],
    ],
  };
}

/** Every entry of the drift report in `DIFF_KINDS`: a file listed in two fields counts twice, as
    the report does. */
export function discrepancies(drift: Record<string, unknown> | null): number {
  return DIFF_KINDS.reduce((sum, [field]) => sum + driftCount(drift?.[field]), 0);
}

/** The drift fields whose files the lock already lists as managed. */
const MANAGED_FIELDS = ["conflict", "package_changed", "local_changed", "missing", "retired"];

/** The managed files of the lock the update leaves as they are: every managed file the drift report
    does not list as changed, missing or retired. */
export function unchangedFiles(managed: number, drift: Record<string, unknown> | null): number {
  const listed = new Set(MANAGED_FIELDS.flatMap((field) => (Array.isArray(drift?.[field]) ? (drift![field] as unknown[]) : [])));
  return Math.max(0, managed - listed.size);
}

/** A normal update stops on conflicts: said in the plan (`_stop_warning`, wide terminal). */
export function stopWarning(drift: Record<string, unknown> | null, mode: UpdateMode, t: Translate, language: Language): readonly [string, string] | null {
  const conflicts = driftCount(drift?.conflict);
  if (!conflicts || mode !== "update") return null;
  return [
    `${t("Обычное обновление остановится:")} ${conflictsText(conflicts, language)}`,
    t("Выберите режим с перезаписью или разберите файл вручную (см. diff ниже)."),
  ];
}

/** Why «Обновить» is unavailable, or null (`_plan_reasons` without the busy console). */
export function planReason(facts: UpdateHarnessFacts, mode: UpdateMode, selected: readonly string[]): string | null {
  if (!facts.state.installed) return "Harness не установлен";
  if (mode === SEED_MODE && selected.length === 0) return "Отметьте хотя бы один файл";
  return null;
}

/** The CLI line the mode runs (`entry.cli_line`, `seed_update_entry`). */
export function updateArgv(mode: UpdateMode, repo: string, seeds: readonly string[]): string[] {
  if (mode === "update-force-managed") return ["harness", "update", repo, "--force-managed-files"];
  if (mode === SEED_MODE) return ["harness", "update", repo, ...seeds.flatMap((path) => ["--force-seed-file", path])];
  return ["harness", "update", repo];
}
export const updateCommand = (mode: UpdateMode, repo: string, seeds: readonly string[]) => shellJoin(updateArgv(mode, repo, seeds));

export interface DiffFile {
  path: string;
  field: string;
  tag: string;
  meaning: string;
  tone: Tone;
}

/** The file name and its folder, as the list shows them on two lines. */
export function splitPath(path: string): { name: string; dir: string } {
  const cut = path.lastIndexOf("/");
  return cut < 0 ? { name: path, dir: "" } : { name: path.slice(cut + 1), dir: path.slice(0, cut) };
}

export type FileFilter = "all" | "conflict" | "update" | "local" | "seed";
/** The filter pills of the file list: (filter, dot, the drift fields it keeps). The seed pill keeps
    every seed file, whatever group the file is listed in. */
export const FILE_FILTERS: readonly (readonly [Exclude<FileFilter, "all">, Dot, string, readonly string[]])[] = [
  ["conflict", "err", "Конфликт", ["conflict"]],
  ["update", "ok", "Обновятся и добавятся", ["package_changed", "added"]],
  ["local", "warn", "Остальные изменения", ["missing", "retired", "local_changed"]],
  ["seed", "warn", "Seed", []],
];

/** The files `filter` keeps. */
export function filterFiles(files: readonly DiffFile[], filter: FileFilter, seeds: readonly string[]): DiffFile[] {
  if (filter === "all") return [...files];
  if (filter === "seed") return files.filter((file) => seeds.includes(file.path));
  const fields = FILE_FILTERS.find(([key]) => key === filter)?.[3] ?? [];
  return files.filter((file) => fields.includes(file.field));
}

/** The listed files in the TUI order: by kind, sorted, each file once (`_fill_diff_files`). */
export function diffFiles(drift: Record<string, unknown> | null): DiffFile[] {
  const seen = new Set<string>();
  const files: DiffFile[] = [];
  for (const [field, tag, meaning, tone] of DIFF_KINDS) {
    const paths = drift?.[field];
    if (!Array.isArray(paths)) continue;
    for (const path of paths.filter((item): item is string => typeof item === "string").sort()) {
      if (seen.has(path)) continue;
      seen.add(path);
      files.push({ path, field, tag, meaning, tone });
    }
  }
  return files;
}

/** The diff text in `language`: the English headers name the project and the update. */
export function diffText(text: string, language: Language): string {
  if (language !== "en") return text;
  return text.replace("--- проект/", "--- project/").replace("+++ после обновления/", "+++ after update/");
}

/** The seed files of the drift report. */
export function seedFiles(drift: Record<string, unknown> | null): string[] {
  const paths = drift?.seed_differing;
  return Array.isArray(paths) ? paths.filter((item): item is string => typeof item === "string") : [];
}

/** The wall-clock time of a snapshot `ageSeconds` old, as the mockup's `HH:MM:SS`. */
export function snapshotClock(ageSeconds: number | null, language: Language, now: number = Date.now()): string {
  return new Intl.DateTimeFormat(language, { timeStyle: "medium", hour12: false }).format(new Date(now - (ageSeconds ?? 0) * 1000));
}

export type MigrationState = "pending" | "done" | "nodata" | "after";
export interface MigrationStep {
  num: string;
  title: string;
  caption: string;
  state: MigrationState;
}

/** The four steps of the runtime-store migration plan (`migration-track` of the mockup) from the
    project's store facts; the console only shows the plan and never runs a migration. */
export function migrationSteps(store: StoreFacts | null, target: number | null, t: Translate): MigrationStep[] {
  const from = store?.schema ?? null;
  const schema = `Ledger v${from ?? "?"} → v${target ?? "?"}`;
  const migrated = store?.authority === "runtime-store";
  if (migrated) {
    return [
      { num: "01", title: "Backup", caption: t("факт резервной копии в указателе не хранится"), state: "nodata" },
      { num: "02", title: `Ledger v${from ?? "?"}${store?.db_schema != null ? ` · DB v${store.db_schema}` : ""}`, caption: t("формат указателя runtime-store"), state: "done" },
      { num: "03", title: "Cutover", caption: store?.cutover_at ? store.cutover_at.slice(0, 16).replace("T", " ") : t("время cutover не записано"), state: "done" },
      { num: "04", title: "Health", caption: t("harness health после шага"), state: "after" },
    ];
  }
  return [
    { num: "01", title: "Backup", caption: t("копия runtime.db до записи"), state: "pending" },
    { num: "02", title: schema, caption: t("миграция формата ledger.json"), state: "pending" },
    { num: "03", title: "Cutover", caption: "authority → runtime-store", state: "pending" },
    { num: "04", title: "Health", caption: t("harness health после шага"), state: "after" },
  ];
}
