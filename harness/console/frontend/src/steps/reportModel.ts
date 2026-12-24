/* Pure React-free parsers and normalizers for the 7 structured role reports rendered on the
   Agent Activity «Сессия» tab (Variant B). All fields from reports.report are untrusted role output
   and are normalized defensively into plain typed structures. */
import type { BatchCommits } from "../ws/batchCommits";
import type { ReportBody } from "../ws/ledger";
import type { RosterDispatch } from "../ws/steps";
import type { WorkerStepItem } from "../ws/worker";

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

export interface DeveloperCommitFile {
  path: string;
  shortPath: string;
  status: "A" | "M" | "D" | "T" | "?";
  added: number | null;
  deleted: number | null;
}

export interface DeveloperCommitItem {
  sha: string;
  subject: string;
  files: DeveloperCommitFile[];
}

export interface DeveloperReportModel {
  outcome: string;
  commitCount: number;
  fileCount: number;
  addedLines: number | null;
  deletedLines: number | null;
  checksPassed: number;
  checksTotal: number;
  commits: DeveloperCommitItem[];
  checks: CheckItem[];
  risks: StatusDetail;
  blockers: StatusDetail;
  rawText: string;
}

export type FindingSeverity = "blocker" | "warn" | "info";
export type ReviewAxis = "standards" | "spec";

export interface ReviewFindingItem {
  severity: FindingSeverity;
  axis: ReviewAxis;
  location: string;
  shortLocation: string;
  summary: string;
  evidence: string;
}

export interface ReviewAxisVerdict {
  axis: ReviewAxis;
  verdict: string;
  summary: string;
}

export interface ReviewCriterionItem {
  criterion: string;
  status: "met" | "unmet" | "unverified";
  evidence: string;
}

export interface ReviewReportModel {
  outcome: string;
  recommendation: string;
  nextAction: string;
  findings: ReviewFindingItem[];
  axes: ReviewAxisVerdict[];
  criteria: ReviewCriterionItem[];
  risks: StatusDetail;
  blockers: StatusDetail;
  conclusionMarkdown: string;
}

export function shortRelativePath(path: string): string {
  const clean = path.replace(/\\/g, "/").replace(/^\.\//, "").trim();
  const parts = clean.split("/").filter(Boolean);
  if (parts.length <= 2) return clean;
  return `…/${parts.slice(-2).join("/")}`;
}

function normalizeFileStatus(raw: string): DeveloperCommitFile["status"] {
  const upper = raw.trim().toUpperCase();
  if (upper === "A" || upper === "M" || upper === "D" || upper === "T") return upper;
  return "?";
}

export function parseDeveloperReport(
  report: ReportBody | null,
  sessionCommitsData?: BatchCommits | null,
  session?: Pick<RosterDispatch, "dispatch_id"> | null,
  fallbackText = "",
): DeveloperReportModel {
  const outcome = report ? asString(report.outcome) : "";
  const checks = parseChecks(report?.checks_run);
  const checksPassed = checks.filter((c) => c.result === "pass").length;
  const risks = parseStatusDetail(report?.risks);
  const blockers = parseStatusDetail(report?.blockers);

  const matchedCommits =
    sessionCommitsData && session
      ? sessionCommitsData.commits.filter((commit) => commit.dispatch_id === session.dispatch_id)
      : [];

  let commits: DeveloperCommitItem[] = [];
  let addedLines: number | null = null;
  let deletedLines: number | null = null;
  const uniquePaths = new Set<string>();

  if (matchedCommits.length > 0) {
    let sumAdd = 0;
    let sumDel = 0;
    let hasDelta = false;
    commits = matchedCommits.map((commit) => {
      const files: DeveloperCommitFile[] = commit.files.map((file) => {
        uniquePaths.add(file.path);
        if (typeof file.added === "number") {
          sumAdd += file.added;
          hasDelta = true;
        }
        if (typeof file.deleted === "number") {
          sumDel += file.deleted;
          hasDelta = true;
        }
        return {
          path: file.path,
          shortPath: shortRelativePath(file.path),
          status: normalizeFileStatus(file.status),
          added: file.added,
          deleted: file.deleted,
        };
      });
      return { sha: commit.sha, subject: commit.subject, files };
    });
    if (hasDelta) {
      addedLines = sumAdd;
      deletedLines = sumDel;
    }
  } else if (report) {
    const sha = asString(report.commit_sha).trim();
    const changedFiles = asStrings(report.changed_files);
    for (const path of changedFiles) uniquePaths.add(path);
    if (sha || changedFiles.length > 0) {
      commits = [
        {
          sha: sha || "—",
          subject: asString(report.commit_subject || report.summary).trim() || sha.slice(0, 8),
          files: changedFiles.map((path) => ({
            path,
            shortPath: shortRelativePath(path),
            status: "M",
            added: null,
            deleted: null,
          })),
        },
      ];
    }
  }

  return {
    outcome,
    commitCount: commits.length,
    fileCount: uniquePaths.size,
    addedLines,
    deletedLines,
    checksPassed,
    checksTotal: checks.length,
    commits,
    checks,
    risks,
    blockers,
    rawText: rawReportText(report, fallbackText),
  };
}

const FILE_LINE_RE = /([A-Za-z0-9_./-]+\.[A-Za-z0-9]+:\d+(?::\d+)?)/;

function normalizeSeverity(raw: unknown): FindingSeverity {
  const value = asString(raw).trim().toLowerCase();
  if (value === "blocker" || value === "critical" || value === "error" || value === "high") return "blocker";
  if (value === "warn" || value === "warning" || value === "medium" || value === "moderate") return "warn";
  return "info";
}

function extractLocation(finding: Record<string, unknown>, evidence: string, summary: string): string {
  const explicitFile = asString(finding.file || finding.path).trim();
  const explicitLine = finding.line;
  if (explicitFile) {
    if (typeof explicitLine === "number" && Number.isFinite(explicitLine)) return `${explicitFile}:${explicitLine}`;
    if (typeof explicitLine === "string" && /^\d+$/.test(explicitLine.trim())) return `${explicitFile}:${explicitLine.trim()}`;
    return explicitFile;
  }
  const match = FILE_LINE_RE.exec(evidence) ?? FILE_LINE_RE.exec(summary);
  return match ? match[1]! : "";
}

export function parseReviewReport(report: ReportBody | null, fallbackText = ""): ReviewReportModel {
  const outcome = report ? asString(report.outcome) : "";
  const reviewObj = report && isRecord(report.review) ? report.review : null;
  const recommendation =
    (report ? asString(report.recommendation).trim() : "") ||
    (reviewObj ? asString(reviewObj.recommendation).trim() : "");
  const nextAction = report ? asString(report.next_coordinator_action).trim() : "";
  const risks = parseStatusDetail(report?.risks);
  const blockers = parseStatusDetail(report?.blockers);
  const findings: ReviewFindingItem[] = [];
  const axes: ReviewAxisVerdict[] = [];
  const criteria: ReviewCriterionItem[] = [];

  for (const axis of ["standards", "spec"] as const) {
    const axisObj = reviewObj && isRecord(reviewObj[axis]) ? reviewObj[axis] : null;
    if (!axisObj) continue;
    axes.push({
      axis,
      verdict: asString(axisObj.verdict || axisObj.severity || axisObj.status || axisObj.result).trim(),
      summary: asString(axisObj.summary).trim(),
    });
    const rawFindings = Array.isArray(axisObj.findings) ? axisObj.findings : [];
    for (const raw of rawFindings) {
      if (!isRecord(raw)) continue;
      const summary = asString(raw.summary || raw.message || raw.title).trim();
      const evidence = asString(raw.evidence || raw.details).trim();
      const location = extractLocation(raw, evidence, summary);
      findings.push({
        severity: normalizeSeverity(raw.severity ?? raw.level),
        axis,
        location,
        shortLocation: location ? shortRelativePath(location) : "",
        summary: summary || evidence || "—",
        evidence,
      });
    }
    if (axis === "spec" && Array.isArray(axisObj.criteria)) {
      for (const raw of axisObj.criteria) {
        if (!isRecord(raw)) continue;
        const criterion = asString(raw.criterion || raw.text).trim();
        if (!criterion) continue;
        const rawStatus = asString(raw.status).trim().toLowerCase();
        const status: ReviewCriterionItem["status"] =
          rawStatus === "met" ? "met" : rawStatus === "unmet" || rawStatus === "fail" ? "unmet" : "unverified";
        criteria.push({ criterion, status, evidence: asString(raw.evidence).trim() });
      }
    }
  }

  const output = report ? asString(report.output).trim() : "";
  const conclusionMarkdown = output || fallbackText.trim();

  return {
    outcome,
    recommendation,
    nextAction,
    findings,
    axes,
    criteria,
    risks,
    blockers,
    conclusionMarkdown,
  };
}

export interface QaStageItem {
  id: string;
  name: string;
  status: "pass" | "fail" | "skip";
  exitCode: number | null;
  durationSeconds: number | null;
  details: string;
}

export interface QaReportModel {
  stages: QaStageItem[];
  passed: number;
  failed: number;
  skipped: number;
  artifactSha256: string | null;
  risks: StatusDetail;
  blockers: StatusDetail;
  rawText: string;
}

export interface DiagnosticianReportModel {
  rootCause: { source: string; node: string; statement: string } | null;
  redTest: { path: string; testId: string } | null;
  commitPlan: CommitPlanEntry[];
  risks: StatusDetail;
  blockers: StatusDetail;
  rawText: string;
}

export interface VerificationReportModel {
  commitSha: string;
  checks: CheckItem[];
  passed: number;
  failed: number;
  skipped: number;
  risks: StatusDetail;
  blockers: StatusDetail;
  rawText: string;
}

export interface PublishReportModel {
  commitSha: string;
  branch: string;
  prUrl: string;
  prState: string | null;
  checks: CheckItem[];
  changedFiles: string[];
  risks: StatusDetail;
  blockers: StatusDetail;
  rawText: string;
}

const QA_ARTIFACT_LOG_RE = /qa-artifacts\/([0-9a-f]{64})\.log/;
const QA_ARTIFACT_SHA_RE = /sha256:([0-9a-f]{64})/;
const STAGE_RESULT_RE = /^([^:]+):\s*(pass|passed|ok|fail|failed|error|skip|skipped|not_run)(?:\s*·\s*exit\s+(-?\d+))?(?:\s*·\s*([\d.]+)\s*s)?/i;

export function extractQaArtifactSha256(output: string): string | null {
  const logMatch = QA_ARTIFACT_LOG_RE.exec(output);
  if (logMatch) return logMatch[1]!;
  const shaMatch = QA_ARTIFACT_SHA_RE.exec(output);
  return shaMatch ? shaMatch[1]! : null;
}

function toStageStatus(result: CheckItem["result"]): QaStageItem["status"] {
  if (result === "pass") return "pass";
  if (result === "fail") return "fail";
  return "skip";
}

export function parseQaReport(
  report: ReportBody | null,
  steps: readonly WorkerStepItem[] = [],
  fallbackText = "",
): QaReportModel {
  const stages: QaStageItem[] = [];
  const qaStagesObj = report && isRecord(report.qa_stages) ? report.qa_stages : null;
  const rawStages = qaStagesObj && Array.isArray(qaStagesObj.stages) ? qaStagesObj.stages : [];

  if (rawStages.length > 0) {
    for (let i = 0; i < rawStages.length; i += 1) {
      const raw = rawStages[i];
      if (!isRecord(raw)) continue;
      const name = asString(raw.stage_id || raw.name || raw.stage || raw.command).trim() || `stage-${i + 1}`;
      const exitCode = typeof raw.exit_code === "number" && Number.isFinite(raw.exit_code) ? raw.exit_code : null;
      const durationSeconds =
        typeof raw.duration_seconds === "number" && Number.isFinite(raw.duration_seconds) ? raw.duration_seconds : null;
      const details = asString(raw.diagnostics || raw.evidence || raw.tail || raw.output || raw.message).trim();
      stages.push({
        id: name,
        name,
        status: toStageStatus(parseCheckResult(raw.result ?? raw.status ?? raw.outcome)),
        exitCode,
        durationSeconds,
        details,
      });
    }
  } else {
    const checks = parseChecks(report?.checks_run);
    for (let i = 0; i < checks.length; i += 1) {
      const check = checks[i]!;
      stages.push({
        id: `${check.command}-${i}`,
        name: check.command,
        status: toStageStatus(check.result),
        exitCode: check.exitCode,
        durationSeconds: check.durationSeconds,
        details: check.evidence,
      });
    }
  }

  if (stages.length === 0 && steps.length > 0) {
    let activeName = "";
    let buffer: string[] = [];
    for (const step of steps) {
      if (step.kind === "stage") {
        activeName = step.text.trim();
        buffer = [];
      } else if (step.kind === "output" && activeName) {
        buffer.push(step.text);
      } else if (step.kind === "stage-result") {
        const match = STAGE_RESULT_RE.exec(step.text.trim());
        const name = (match ? match[1]!.trim() : activeName) || `stage-${stages.length + 1}`;
        const status = toStageStatus(parseCheckResult(match ? match[2] : "skip"));
        const exitCode = match && match[3] !== undefined ? Number(match[3]) : null;
        const durationSeconds = match && match[4] !== undefined ? Number(match[4]) : null;
        stages.push({
          id: `${name}-${stages.length}`,
          name,
          status,
          exitCode: Number.isFinite(exitCode) ? exitCode : null,
          durationSeconds: Number.isFinite(durationSeconds) ? durationSeconds : null,
          details: buffer.join("\n").trim(),
        });
        activeName = "";
        buffer = [];
      }
    }
  }

  const passed = stages.filter((s) => s.status === "pass").length;
  const failed = stages.filter((s) => s.status === "fail").length;
  const skipped = stages.filter((s) => s.status === "skip").length;
  const combinedOutput = [report ? asString(report.output) : "", fallbackText].filter(Boolean).join("\n");
  const explicitArtifact = report ? asString(report.artifact || report.qa_artifact) : "";
  const artifactSha256 = extractQaArtifactSha256(`${explicitArtifact}\n${combinedOutput}`);

  return {
    stages,
    passed,
    failed,
    skipped,
    artifactSha256,
    risks: parseStatusDetail(report?.risks),
    blockers: parseStatusDetail(report?.blockers),
    rawText: rawReportText(report, fallbackText),
  };
}

export function parseDiagnosticianReport(report: ReportBody | null, fallbackText = ""): DiagnosticianReportModel {
  const rc = report && isRecord(report.root_cause) ? report.root_cause : null;
  const rt = report && isRecord(report.red_test) ? report.red_test : null;
  return {
    rootCause: rc
      ? {
          source: asString(rc.source).trim(),
          node: asString(rc.node).trim(),
          statement: asString(rc.statement || rc.summary).trim(),
        }
      : null,
    redTest: rt
      ? {
          path: asString(rt.path).trim(),
          testId: asString(rt.test_id || rt.testId).trim(),
        }
      : null,
    commitPlan: parseCommitPlan(report?.commit_plan),
    risks: parseStatusDetail(report?.risks),
    blockers: parseStatusDetail(report?.blockers),
    rawText: rawReportText(report, fallbackText),
  };
}

export function parseVerificationReport(report: ReportBody | null, fallbackText = ""): VerificationReportModel {
  const checks = parseChecks(report?.checks_run);
  return {
    commitSha: report ? asString(report.commit_sha).trim() : "",
    checks,
    passed: checks.filter((c) => c.result === "pass").length,
    failed: checks.filter((c) => c.result === "fail").length,
    skipped: checks.filter((c) => c.result === "skip").length,
    risks: parseStatusDetail(report?.risks),
    blockers: parseStatusDetail(report?.blockers),
    rawText: rawReportText(report, fallbackText),
  };
}

export function parsePublishReport(
  report: ReportBody | null,
  meta: { branch?: string; prState?: string | null; prUrl?: string } = {},
  fallbackText = "",
): PublishReportModel {
  return {
    commitSha: report ? asString(report.commit_sha).trim() : "",
    branch: (report ? asString(report.branch).trim() : "") || meta.branch || "",
    prUrl: meta.prUrl || (report ? asString(report.pr_url).trim() : ""),
    prState: meta.prState ?? null,
    checks: parseChecks(report?.checks_run),
    changedFiles: asStrings(report?.changed_files),
    risks: parseStatusDetail(report?.risks),
    blockers: parseStatusDetail(report?.blockers),
    rawText: rawReportText(report, fallbackText),
  };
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
