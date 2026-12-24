/* Pure React-free parsers and normalizers for the 7 structured role reports rendered on the
   Agent Activity «Сессия» tab (Variant B). All fields from reports.report are untrusted role output
   and are normalized defensively into plain typed structures. */
import type { ReportBody } from "../ws/ledger";

export type ReportRole =
  | "architect"
  | "diagnostician"
  | "developer"
  | "code-review"
  | "qa"
  | "verification"
  | "publish";

export type RiskStatus = "none" | "present" | "unknown";

export interface StatusDetail {
  status: RiskStatus;
  details: string;
}

export interface CheckItem {
  command: string;
  result: "pass" | "fail" | "skip" | "unknown";
  evidence: string;
  exitCode: number | null;
  durationSeconds: number | null;
}

export interface CommitPlanEntry {
  id: string;
  summary: string;
  covers: string[];
  expectedPaths: string[];
}

export type ArchitectSectionId =
  | "conclusion"
  | "options"
  | "architecture"
  | "tradeoffs"
  | "dod"
  | "tdd"
  | "checks"
  | "risks";

export interface ArchitectSection {
  id: ArchitectSectionId;
  titleRu: string;
  titleEn: string;
  body: string;
  items: string[];
}

export interface ArchitectReportModel {
  commitPlan: CommitPlanEntry[];
  sections: ArchitectSection[];
  risks: StatusDetail;
  blockers: StatusDetail;
  checks: CheckItem[];
  rawText: string;
}

export const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export const asString = (value: unknown): string => (typeof value === "string" ? value : "");

export const asStrings = (value: unknown): string[] =>
  Array.isArray(value)
    ? value
        .map((item) => (typeof item === "string" ? item : typeof item === "number" ? String(item) : ""))
        .filter((item) => item.length > 0)
    : [];

export function normalizeReportRole(role: string, purpose?: string | null): ReportRole | null {
  if (purpose === "publish") return "publish";
  const key = role.trim().toLowerCase();
  if (key === "review" || key === "code-review") return "code-review";
  if (key === "architect" || key === "diagnostician" || key === "developer" || key === "qa" || key === "verification" || key === "publish") {
    return key;
  }
  return null;
}

export function parseStatusDetail(value: unknown): StatusDetail {
  if (isRecord(value)) {
    const rawStatus = asString(value.status).trim().toLowerCase();
    const details = asString(value.details).trim();
    if (rawStatus === "none") return { status: "none", details };
    if (rawStatus === "present") return { status: "present", details };
    return { status: details ? "present" : "unknown", details };
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return { status: "unknown", details: "" };
    if (["none", "нет", "absent"].includes(trimmed.toLowerCase())) return { status: "none", details: "" };
    return { status: "present", details: trimmed };
  }
  return { status: "unknown", details: "" };
}

export function parseCheckResult(value: unknown): CheckItem["result"] {
  const raw = asString(value).trim().toLowerCase();
  if (raw === "pass" || raw === "passed" || raw === "ok") return "pass";
  if (raw === "fail" || raw === "failed" || raw === "error") return "fail";
  if (raw === "not_run" || raw === "skip" || raw === "skipped") return "skip";
  return "unknown";
}

export function parseChecks(value: unknown): CheckItem[] {
  if (!Array.isArray(value)) return [];
  const items: CheckItem[] = [];
  for (const raw of value) {
    if (!isRecord(raw)) continue;
    const command = asString(raw.command || raw.name || raw.stage_id || raw.stage).trim();
    if (!command) continue;
    const exitCode = typeof raw.exit_code === "number" && Number.isFinite(raw.exit_code) ? raw.exit_code : null;
    const durationSeconds =
      typeof raw.duration_seconds === "number" && Number.isFinite(raw.duration_seconds) ? raw.duration_seconds : null;
    const evidence = asString(raw.evidence || raw.details || raw.output || raw.message).trim();
    items.push({
      command,
      result: parseCheckResult(raw.result ?? raw.status ?? raw.outcome),
      evidence,
      exitCode,
      durationSeconds,
    });
  }
  return items;
}

export function parseCommitPlan(value: unknown): CommitPlanEntry[] {
  if (!Array.isArray(value)) return [];
  const entries: CommitPlanEntry[] = [];
  for (let i = 0; i < value.length; i += 1) {
    const raw = value[i];
    if (!isRecord(raw)) continue;
    const id = asString(raw.id).trim() || `c${i + 1}`;
    const summary = asString(raw.summary || raw.title).trim();
    const covers = asStrings(raw.covers);
    const expectedPaths = asStrings(raw.expected_paths ?? raw.paths);
    entries.push({ id, summary, covers, expectedPaths });
  }
  return entries;
}

export function rawReportText(report: ReportBody | null, fallbackText = ""): string {
  const output = report ? asString(report.output).trim() : "";
  const fallback = fallbackText.trim();
  if (output && fallback && output !== fallback) return `${output}\n\n${fallback}`;
  return output || fallback;
}

/** Extract markdown sections keyed by lowercased heading text (supports `## ` and `### `). */
export function parseMarkdownSections(markdown: string): Map<string, string> {
  const result = new Map<string, string>();
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  let current: string | null = null;
  let buffer: string[] = [];
  const flush = () => {
    if (current !== null) {
      const text = buffer.join("\n").trim();
      if (text) {
        const prev = result.get(current);
        result.set(current, prev ? `${prev}\n\n${text}` : text);
      }
    }
    buffer = [];
  };
  for (const line of lines) {
    const heading = /^#{2,3}\s+(.+?)\s*$/.exec(line);
    if (heading) {
      flush();
      current = heading[1]!.trim().toLowerCase();
      continue;
    }
    if (current !== null) buffer.push(line);
  }
  flush();
  return result;
}

interface ArchitectSectionSpec {
  id: ArchitectSectionId;
  titleRu: string;
  titleEn: string;
  aliases: readonly string[];
}

export const ARCHITECT_SECTION_SPECS: readonly ArchitectSectionSpec[] = [
  {
    id: "conclusion",
    titleRu: "Вывод",
    titleEn: "Conclusion",
    aliases: ["вывод", "conclusion", "summary", "резюме", "итог"],
  },
  {
    id: "options",
    titleRu: "Рассмотренные варианты",
    titleEn: "Options considered",
    aliases: ["рассмотренные варианты", "options considered", "options", "варианты", "alternatives"],
  },
  {
    id: "architecture",
    titleRu: "Выбранная архитектура и контракты",
    titleEn: "Chosen architecture and contracts",
    aliases: [
      "выбранная архитектура и контракты",
      "chosen architecture and contracts",
      "архитектура и контракты",
      "выбранная архитектура",
      "chosen architecture",
      "architecture and contracts",
    ],
  },
  {
    id: "tradeoffs",
    titleRu: "Компромиссы и риски",
    titleEn: "Trade-offs and risks",
    aliases: [
      "компромиссы и риски",
      "trade-offs and risks",
      "tradeoffs and risks",
      "компромиссы",
      "trade-offs",
      "tradeoffs",
    ],
  },
  {
    id: "dod",
    titleRu: "Покрытие DoD",
    titleEn: "DoD coverage",
    aliases: ["покрытие dod", "dod coverage", "definition of done coverage", "покрытие критериев"],
  },
  {
    id: "tdd",
    titleRu: "Первые швы TDD",
    titleEn: "First TDD seams",
    aliases: ["первые швы tdd", "first tdd seams", "tdd seams", "швы tdd"],
  },
  {
    id: "checks",
    titleRu: "Проверки архитектора",
    titleEn: "Architect checks",
    aliases: ["проверки архитектора", "architect checks", "checks", "проверки"],
  },
  {
    id: "risks",
    titleRu: "Риски",
    titleEn: "Risks",
    aliases: ["риски", "risks", "остаточные риски", "residual risks"],
  },
];

function matchSectionBody(sections: Map<string, string>, aliases: readonly string[]): string {
  for (const alias of aliases) {
    const exact = sections.get(alias);
    if (exact) return exact;
  }
  for (const [heading, body] of sections.entries()) {
    if (aliases.some((alias) => heading.startsWith(alias))) return body;
  }
  return "";
}

function formatCheckLine(check: CheckItem): string {
  const parts = [`${check.command}: ${check.result}`];
  if (check.exitCode !== null) parts.push(`exit ${check.exitCode}`);
  if (check.durationSeconds !== null) parts.push(`${check.durationSeconds}s`);
  if (check.evidence) parts.push(check.evidence);
  return parts.join(" · ");
}

export function parseArchitectReport(report: ReportBody | null, fallbackText = ""): ArchitectReportModel {
  const output = report ? asString(report.output) : fallbackText;
  const parsed = parseMarkdownSections(output);
  const commitPlan = parseCommitPlan(report?.commit_plan);
  const checks = parseChecks(report?.checks_run);
  const risks = parseStatusDetail(report?.risks);
  const blockers = parseStatusDetail(report?.blockers);

  const sections: ArchitectSection[] = ARCHITECT_SECTION_SPECS.map((spec) => {
    const body = matchSectionBody(parsed, spec.aliases);
    const items: string[] = [];
    if (spec.id === "dod" && !body && commitPlan.length > 0) {
      for (const entry of commitPlan) {
        if (entry.covers.length > 0) {
          items.push(`DoD ${entry.covers.join(", ")} → ${entry.id}`);
        }
      }
    }
    if (spec.id === "checks" && checks.length > 0) {
      for (const check of checks) items.push(formatCheckLine(check));
    }
    if (spec.id === "risks" && risks.status === "present" && risks.details) {
      items.push(risks.details);
    } else if (spec.id === "risks" && !body && risks.status === "none") {
      items.push("none");
    }
    return {
      id: spec.id,
      titleRu: spec.titleRu,
      titleEn: spec.titleEn,
      body,
      items,
    };
  });

  return {
    commitPlan,
    sections,
    risks,
    blockers,
    checks,
    rawText: rawReportText(report, fallbackText),
  };
}
