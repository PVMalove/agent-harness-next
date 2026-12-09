/* The facts the FMEA screen derives from one fmea.snapshot reply (v4 R9): the domain labels of
   the approved mockup, the catalog filter, the integrity score and the coverage cards. Every
   figure comes from the reply; nothing here invents a count. */
import type { FmeaDomain, FmeaEntry, FmeaOutcome, FmeaSnapshot } from "../ws/fmea";

export type Tone = "ok" | "warn" | "err" | "idle";
export type DomainFilter = FmeaDomain | "all";

/** The short chip label of a domain, as the mockup names it. */
export const DOMAIN_LABEL: Readonly<Record<FmeaDomain, string>> = {
  orchestration: "Оркестр.",
  tooling: "CLI",
  hooks: "Хуки",
  context: "Контекст",
  qa: "QA",
  fmea: "БД",
};

/** The entries the domain chip and the search keep, in catalog order. The search reads the fields
    the mockup searches: slug, FmeaId, GUID, mode, detection, recovery and the test node id. */
export function filterEntries(entries: readonly FmeaEntry[], domain: DomainFilter, query: string): FmeaEntry[] {
  const needle = query.trim().toLowerCase();
  return entries.filter((entry) => {
    if (domain !== "all" && entry.domain !== domain) return false;
    if (!needle) return true;
    return [entry.title, entry.member, entry.id, entry.mode, entry.detection, entry.recovery, entry.test].some((field) =>
      field.toLowerCase().includes(needle),
    );
  });
}

/** The test modules of the catalog: the files of the recovery test node ids. */
export const testModules = (entries: readonly FmeaEntry[]): number => new Set(entries.map((entry) => entry.test.split("::")[0])).size;

export interface Check {
  id: "catalog" | "ids" | "db" | "tests";
  tone: Tone;
}

/** The four integrity checks of the catalog artifacts and their tones. */
export function checks(snapshot: FmeaSnapshot): Check[] {
  const { catalog, ids, db, tests } = snapshot.integrity;
  return [
    { id: "catalog", tone: catalog.state === "ok" ? "ok" : "err" },
    { id: "ids", tone: ids.state === "synced" ? "ok" : ids.state === "drift" ? "warn" : "err" },
    { id: "db", tone: db.state === "built" ? "ok" : db.state === "stale" ? "warn" : "err" },
    { id: "tests", tone: !tests.checked ? "idle" : tests.found === tests.total ? "ok" : "warn" },
  ];
}

/** The worst tone of the checks: an error before a warning before an unchecked fact. */
export function worst(tones: readonly Tone[]): Tone {
  for (const tone of ["err", "warn", "idle"] as const) if (tones.includes(tone)) return tone;
  return "ok";
}

export const OUTCOME_TONE: Readonly<Record<FmeaOutcome, Tone>> = { recovered: "ok", stopped: "err", open: "warn" };
export const OUTCOME_LABEL: Readonly<Record<FmeaOutcome, string>> = {
  recovered: "Восстановлен",
  stopped: "Остановка → RCA",
  open: "Открыт",
};

export interface Coverage {
  id: string;
  title: string;
  domains: readonly FmeaDomain[];
}

/** The coverage cards of the mockup: the context and QA domains share one card. */
export const COVERAGE: readonly Coverage[] = [
  { id: "orchestration", title: "Оркестрация (Python)", domains: ["orchestration"] },
  { id: "tooling", title: "Инструменты и CLI", domains: ["tooling"] },
  { id: "hooks", title: "Хуки безопасности", domains: ["hooks"] },
  { id: "context", title: "Контекст, Git и QA", domains: ["context", "qa"] },
  { id: "fmea", title: "FMEA БД (.harness/fmea.db)", domains: ["fmea"] },
];

export interface CoverageFacts {
  entries: number;
  /** Recovery tests the test files define; null when the tests are not shipped. */
  tests: number | null;
  /** Triggers of the shown journal feed whose failure mode is in these domains. */
  triggers: number;
  tone: Tone;
}

export function coverageFacts(snapshot: FmeaSnapshot, domains: readonly FmeaDomain[]): CoverageFacts {
  const entries = snapshot.entries.filter((entry) => domains.includes(entry.domain));
  const ids = new Set(entries.map((entry) => entry.id));
  const checked = snapshot.integrity.tests.checked;
  const tests = checked ? entries.filter((entry) => entry.test_found === true).length : null;
  const triggers = snapshot.triggers.filter((trigger) => trigger.fmea_id !== null && ids.has(trigger.fmea_id)).length;
  const tone: Tone = entries.length === 0 ? "idle" : tests === null ? "idle" : tests === entries.length ? "ok" : "warn";
  return { entries: entries.length, tests, triggers, tone };
}

/** The text of a catalog field split at its backticks: odd parts are code. */
export const codeParts = (text: string): string[] => text.split("`");
