/* The fmea.snapshot reply of the FMEA screen: the failure modes of the shipped catalog
   (harness/fmea/catalog.toml) with their domains and commands, the integrity of the catalog
   artifacts and the hook reason codes. ws-schema.json types the paged snapshot text as a string,
   so the shape follows harness/console/kernel/fmea_snapshot.py (`fmea_payload`) by hand. The
   domain of an entry is the server's title rule; the parser never re-derives it. `triggers` are the
   newest triggers of the project's FMEA journal (harness/fmea/triggers.py); the server counts
   their attempts and outcomes (ADR 0046), the parser never re-derives them. A CLI error without
   FMEA is a trigger with a null `fmea_id`, stopped at once. */
import { count, exact, flag, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

export const FMEA_DOMAINS = ["orchestration", "tooling", "hooks", "context", "qa", "fmea"] as const;
export type FmeaDomain = (typeof FMEA_DOMAINS)[number];

export interface FmeaEntry {
  id: string;
  title: string;
  /** The FmeaId member: the title in upper case with `-` as `_`. */
  member: string;
  domain: FmeaDomain;
  mode: string;
  detection: string;
  recovery: string;
  /** The pytest node id of the recovery test. */
  test: string;
  residual_risk: string;
  pytest_command: string;
  show_command: string;
  /** Whether the test file defines the test; null when the recovery tests are not shipped. */
  test_found: boolean | null;
}

export interface FmeaIntegrity {
  catalog: { state: "ok" | "err"; entries: number };
  /** harness/fmea/ids.py against the catalog, in catalog order. */
  ids: { path: string; state: "synced" | "drift" | "missing"; differences: string[] };
  /** The read-only SQLite index `harness fmea show` reads. */
  db: {
    path: string;
    build_command: string;
    rows: number | null;
    state: "built" | "stale" | "missing" | "unreadable";
  };
  tests: { checked: boolean; found: number; total: number; missing: string[] };
}

/** One hook reason code: its failure mode, or why the block has no recovery scenario. */
export interface FmeaHookReason {
  reason_code: string;
  fmea_id: string | null;
  title: string | null;
  no_recovery: string | null;
}

export const FMEA_OUTCOMES = ["recovered", "stopped", "open"] as const;
export type FmeaOutcome = (typeof FMEA_OUTCOMES)[number];

/** One FMEA trigger of the journal, newest first. */
export interface FmeaTrigger {
  at: string;
  /** `hook`, or the CLI that ended with the error: `coordinator`, `harness`, `repo-map`, `delivery-stats`. */
  source: string;
  /** The hook id or the CLI command; null for a record that names neither. */
  origin: string | null;
  /** Null for a stop: a CLI error without FMEA, which stops at once (ADR 0046). */
  fmea_id: string | null;
  /** The catalog title (slug) of the failure mode; null when the catalog lacks the id. */
  title: string | null;
  /** The hook reason code; null for a CLI error. */
  reason_code: string | null;
  /** The error class or code of a CLI error; null for a hook. */
  code: string | null;
  /** Consecutive triggers of this failure mode from this source and origin since their last recovery. */
  attempt: number;
  /** The recovery attempts ADR 0046 allows; an attempt above it stops. */
  budget: number;
  outcome: FmeaOutcome;
  batch: string | null;
  dispatch: string | null;
}

export interface FmeaJournal {
  path: string;
  state: "present" | "absent";
  /** Lines of the journal and its rotated generation. */
  lines: number;
}

export interface FmeaSnapshot {
  catalog_path: string;
  /** Why the catalog could not be read; null when it was. */
  error: string | null;
  entries: FmeaEntry[];
  domains: { id: FmeaDomain; count: number }[];
  integrity: FmeaIntegrity;
  hooks: FmeaHookReason[];
  /** The command that runs every recovery test. */
  suite_command: string;
  triggers: FmeaTrigger[];
  /** The recovery attempts ADR 0046 allows, given even while the journal is empty. */
  budget: number;
  journal: FmeaJournal;
}

const oneOf =
  (values: readonly string[]): Check =>
  (value) =>
    typeof value === "string" && values.includes(value);
const domain = oneOf(FMEA_DOMAINS);

const entry = exact({
  id: string,
  title: string,
  member: string,
  domain,
  mode: string,
  detection: string,
  recovery: string,
  test: string,
  residual_risk: string,
  pytest_command: string,
  show_command: string,
  test_found: nullable(flag),
});

const integrity = exact({
  catalog: exact({ state: oneOf(["ok", "err"]), entries: count }),
  ids: exact({ path: string, state: oneOf(["synced", "drift", "missing"]), differences: list(string) }),
  db: exact({
    path: string,
    build_command: string,
    rows: nullable(count),
    state: oneOf(["built", "stale", "missing", "unreadable"]),
  }),
  tests: exact({ checked: flag, found: count, total: count, missing: list(string) }),
});

const snapshot = exact({
  catalog_path: string,
  error: nullable(string),
  entries: list(entry),
  domains: list(exact({ id: domain, count })),
  integrity,
  hooks: list(
    exact({ reason_code: string, fmea_id: nullable(string), title: nullable(string), no_recovery: nullable(string) }),
  ),
  suite_command: string,
  triggers: list(
    exact({
      at: string,
      source: string,
      origin: nullable(string),
      fmea_id: nullable(string),
      title: nullable(string),
      reason_code: nullable(string),
      code: nullable(string),
      attempt: count,
      budget: count,
      outcome: oneOf(FMEA_OUTCOMES),
      batch: nullable(string),
      dispatch: nullable(string),
    }),
  ),
  budget: count,
  journal: exact({ path: string, state: oneOf(["present", "absent"]), lines: count }),
});

/** The facts of an fmea.snapshot reply, or null for any other shape. */
export function parseFmea(value: unknown): FmeaSnapshot | null {
  return snapshot(value) ? (value as FmeaSnapshot) : null;
}
