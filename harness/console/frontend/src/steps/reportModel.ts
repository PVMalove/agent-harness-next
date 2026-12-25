/* Pure React-free normalizers for structured role reports on the Agent Activity «Сессия» tab.
   Strict structured data only: no regex parsing of free text, no invented defaults, and explicit
   distinction between missing data (null / "missing") and explicitly empty results ([] / "none"). */
import type { BatchCommits } from "../ws/batchCommits";
import type { ReportBody } from "../ws/ledger";
import type { RosterDispatch } from "../ws/steps";

export type ReportRole =
  | "architect"
  | "diagnostician"
  | "developer"
  | "code-review"
  | "qa"
  | "verification"
  | "publish";

export type EvidenceStatusKind = "none" | "present" | "missing";

export interface StatusDetail {
  status: EvidenceStatusKind;
  details: string;
}

export type CheckResultKind = "pass" | "fail" | "not_run" | "unknown";

export interface CheckItem {
  command: string;
  result: CheckResultKind;
  evidence: string;
  exitCode: number | null;
  durationSeconds: number | null;
  notRunReason: string;
  stage: string;
}

export interface CheckedItem {
  title: string;
  status: string;
  details: string;
  unverifiedReason: string;
}

export type FindingSeverity = "blocker" | "warning" | "info";
export type ReviewAxis = "standards" | "spec";

export interface ReviewFindingItem {
  severity: FindingSeverity;
  axis: ReviewAxis;
  file: string;
  line: number | null;
  shortFile: string;
  summary: string;
  evidence: string;
}

export interface CommitPlanEntry {
  id: string;
  summary: string;
  covers: string[];
  expectedPaths: string[];
}

export interface QaArtifactInfo {
  path: string;
  sha256: string;
}

export interface ScopeSummary {
  commits: number | null;
  files: number;
}

export interface DodSummary {
  done: number;
  total: number;
}

export interface DodCoverageItem {
  dodItem: string;
  commits: string[];
  notCovered: string;
}

export interface CarriedClosureItem {
  itemId: string;
  commits: string[];
  notClosed: string;
}

export interface DeveloperCommitFile {
  path: string;
  status: string;
  added: number | null;
  deleted: number | null;
}

export interface DeveloperCommitEntry {
  sha: string;
  subject: string;
  files: DeveloperCommitFile[];
}

export interface QaDiagnosisInfo {
  category: string;
  basis: string;
  signals: string[];
}

export interface UnifiedReportModel {
  role: ReportRole | null;
  verdict: string;
  verdictSource: "recommendation" | "outcome" | "none";
  outcome: string;
  standardsSeverity: string | null;
  specSeverity: string | null;
  dod: DodSummary | null;
  dodCoverage: DodCoverageItem[] | null;
  scope: ScopeSummary | null;
  nextAction: string;
  risks: StatusDetail;
  blockers: StatusDetail;
  prohibitedChanges: StatusDetail;
  divergenceJustification: string | null;
  carriedClosures: CarriedClosureItem[] | null;
  scopeExtensionPaths: string[] | null;
  developerCommits: DeveloperCommitEntry[] | null;
  changedFiles: string[] | null;
  checks: CheckItem[] | null;
  totalDurationSeconds: number | null;
  checkedItems: CheckedItem[] | null;
  findings: ReviewFindingItem[] | null;
  commitPlan: CommitPlanEntry[];
  rootCause: { source: string; node: string; statement: string } | null;
  redTest: { path: string; testId: string } | null;
  qaArtifact: QaArtifactInfo | null;
  qaDiagnosis: QaDiagnosisInfo | null;
  branch: string;
  commitSha: string;
  prUrl: string;
  hasErrors: boolean;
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

/** Strips an absolute worktree root (and parent repo root) literally (no regex) so paths read relative to repo root. */
export function relativeToWorktree(value: string, worktree: string): string {
  const wt = worktree.replace(/\\/g, "/").replace(/\/+$/, "");
  if (!wt || !wt.includes("/")) return value;
  const marker = "/.harness/.sandboxes/worktrees/";
  const markerIdx = wt.indexOf(marker);
  const prefixes = markerIdx > 0 ? [wt, wt.slice(0, markerIdx)] : [wt];
  let out = value.replace(/\\/g, "/");
  for (const prefix of prefixes) {
    out = out.split(`${prefix}/`).join("");
    out = out.split(`${prefix} `).join(". ");
    if (out === prefix) return ".";
    if (out.endsWith(prefix)) out = `${out.slice(0, -prefix.length)}.`;
  }
  return out;
}

export function shortRelativePath(path: string): string {
  const clean = path.replace(/\\/g, "/").trim();
  const trimmed = clean.startsWith("./") ? clean.slice(2) : clean;
  const parts = trimmed.split("/").filter(Boolean);
  if (parts.length <= 3) return trimmed;
  return `…/${parts.slice(-3).join("/")}`;
}

/** Strictly parses `{ status: "none" | "present", details: string }`. Any absent/invalid value is "missing". */
export function parseStatusDetail(value: unknown): StatusDetail {
  if (!isRecord(value)) return { status: "missing", details: "" };
  const rawStatus = asString(value.status).trim().toLowerCase();
  const details = asString(value.details).trim();
  if (rawStatus === "none") return { status: "none", details: "" };
  if (rawStatus === "present") return { status: "present", details };
  return { status: "missing", details: "" };
}

export function parseCheckResult(value: unknown): CheckResultKind {
  const raw = asString(value).trim().toLowerCase();
  if (raw === "pass" || raw === "passed" || raw === "ok") return "pass";
  if (raw === "fail" || raw === "failed" || raw === "error") return "fail";
  if (raw === "not_run" || raw === "skip" || raw === "skipped") return "not_run";
  return "unknown";
}

function asNonNegativeNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function asPositiveInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
}

function isHexSha(value: string): boolean {
  if (value.length < 7 || value.length > 64) return false;
  for (let i = 0; i < value.length; i += 1) {
    const c = value.charCodeAt(i);
    const digit = c >= 48 && c <= 57;
    const lower = c >= 97 && c <= 102;
    const upper = c >= 65 && c <= 70;
    if (!digit && !lower && !upper) return false;
  }
  return true;
}

function isSha256(value: string): boolean {
  if (value.length !== 64) return false;
  for (let i = 0; i < value.length; i += 1) {
    const c = value.charCodeAt(i);
    if (!((c >= 48 && c <= 57) || (c >= 97 && c <= 102))) return false;
  }
  return true;
}

/** Returns null when checks data is absent, [] when explicitly empty, or parsed entries. */
export function parseStructuredChecks(report: ReportBody | null): CheckItem[] | null {
  if (!report) return null;
  const qaStagesObj = isRecord(report.qa_stages) ? report.qa_stages : null;
  if (qaStagesObj && Array.isArray(qaStagesObj.stages)) {
    const checkDurations = new Map<string, number>();
    if (Array.isArray(report.checks_run)) {
      for (const raw of report.checks_run) {
        if (!isRecord(raw)) continue;
        const command = asString(raw.command).trim();
        const duration = asNonNegativeNumber(raw.duration_seconds);
        if (command && duration !== null && !checkDurations.has(command)) {
          checkDurations.set(command, duration);
        }
      }
    }
    const items: CheckItem[] = [];
    for (const raw of qaStagesObj.stages) {
      if (!isRecord(raw)) continue;
      const command = asString(raw.command || raw.stage).trim();
      if (!command) continue;
      const result = parseCheckResult(raw.result);
      const exitCode = typeof raw.exit_code === "number" && Number.isInteger(raw.exit_code) ? raw.exit_code : null;
      const durationSeconds = asNonNegativeNumber(raw.duration_seconds) ?? checkDurations.get(command) ?? null;
      items.push({
        command,
        result,
        evidence: asString(raw.diagnostics || raw.evidence).trim(),
        exitCode,
        durationSeconds,
        notRunReason: result === "not_run" ? asString(raw.not_run_reason).trim() : "",
        stage: asString(raw.stage).trim(),
      });
    }
    // Append any not_run approved checks listed in checks_run beyond qa_stages.stages.
    if (Array.isArray(report.checks_run)) {
      const seen = new Set(items.map((item) => item.command));
      for (const raw of report.checks_run) {
        if (!isRecord(raw)) continue;
        const command = asString(raw.command).trim();
        if (!command || seen.has(command)) continue;
        const result = parseCheckResult(raw.result);
        items.push({
          command,
          result,
          evidence: asString(raw.evidence).trim(),
          exitCode: typeof raw.exit_code === "number" && Number.isInteger(raw.exit_code) ? raw.exit_code : null,
          durationSeconds: asNonNegativeNumber(raw.duration_seconds),
          notRunReason: result === "not_run" ? asString(raw.not_run_reason).trim() : "",
          stage: "",
        });
      }
    }
    return items;
  }
  if (!Array.isArray(report.checks_run)) return null;
  const items: CheckItem[] = [];
  for (const raw of report.checks_run) {
    if (!isRecord(raw)) continue;
    const command = asString(raw.command).trim();
    if (!command) continue;
    const result = parseCheckResult(raw.result);
    items.push({
      command,
      result,
      evidence: asString(raw.evidence).trim(),
      exitCode: typeof raw.exit_code === "number" && Number.isInteger(raw.exit_code) ? raw.exit_code : null,
      durationSeconds: asNonNegativeNumber(raw.duration_seconds),
      notRunReason: result === "not_run" ? asString(raw.not_run_reason).trim() : "",
      stage: "",
    });
  }
  return items;
}

/** Returns null when neither spec.criteria nor checked_items exists, [] when explicitly empty. */
export function parseCheckedItems(report: ReportBody | null): CheckedItem[] | null {
  if (!report) return null;
  const reviewObj = isRecord(report.review) ? report.review : null;
  const specObj = reviewObj && isRecord(reviewObj.spec) ? reviewObj.spec : null;
  if (specObj && Array.isArray(specObj.criteria)) {
    return specObj.criteria
      .filter(isRecord)
      .map((raw) => ({
        title: asString(raw.criterion).trim(),
        status: asString(raw.status).trim().toLowerCase(),
        details: asString(raw.evidence).trim(),
        unverifiedReason: asString(raw.unverified_reason).trim(),
      }))
      .filter((item) => item.title.length > 0);
  }
  if (Array.isArray(report.checked_items)) {
    return report.checked_items
      .filter(isRecord)
      .map((raw) => ({
        title: asString(raw.title).trim(),
        status: asString(raw.status).trim().toLowerCase(),
        details: asString(raw.details).trim(),
        unverifiedReason: "",
      }))
      .filter((item) => item.title.length > 0);
  }
  return null;
}

function normalizeSeverity(raw: unknown): FindingSeverity {
  const value = asString(raw).trim().toLowerCase();
  if (value === "blocker" || value === "error" || value === "critical" || value === "high") return "blocker";
  if (value === "warning" || value === "warn" || value === "medium" || value === "moderate") return "warning";
  return "info";
}

/** Strictly parses review.{standards,spec}.findings without regex location guessing.
    Returns null when review/findings are absent, [] when explicitly empty. */
export function parseReviewFindings(report: ReportBody | null): ReviewFindingItem[] | null {
  if (!report || !isRecord(report.review)) return null;
  const reviewObj = report.review;
  let sawArray = false;
  const items: ReviewFindingItem[] = [];
  for (const axis of ["standards", "spec"] as const) {
    const axisObj = isRecord(reviewObj[axis]) ? reviewObj[axis] : null;
    if (!axisObj || !Array.isArray(axisObj.findings)) continue;
    sawArray = true;
    for (const raw of axisObj.findings) {
      if (!isRecord(raw)) continue;
      const summary = asString(raw.summary).trim();
      const evidence = asString(raw.evidence).trim();
      const file = asString(raw.file).trim();
      const line = asPositiveInt(raw.line);
      items.push({
        severity: normalizeSeverity(raw.severity),
        axis,
        file,
        line,
        shortFile: file ? shortRelativePath(file) : "",
        summary: summary || evidence || "—",
        evidence,
      });
    }
  }
  return sawArray ? items : null;
}

export function parseCommitPlan(value: unknown): CommitPlanEntry[] {
  if (!Array.isArray(value)) return [];
  const entries: CommitPlanEntry[] = [];
  for (let i = 0; i < value.length; i += 1) {
    const raw = value[i];
    if (!isRecord(raw)) continue;
    const id = asString(raw.id).trim() || `c${i + 1}`;
    const summary = asString(raw.summary).trim();
    const covers = asStrings(raw.covers);
    const expectedPaths = asStrings(raw.expected_paths);
    entries.push({ id, summary, covers, expectedPaths });
  }
  return entries;
}

function parseQaArtifact(value: unknown): QaArtifactInfo | null {
  if (!isRecord(value)) return null;
  const path = asString(value.path).trim();
  const sha256 = asString(value.sha256).trim();
  if (!path || !isSha256(sha256)) return null;
  return { path, sha256 };
}

function parseDod(report: ReportBody | null): DodSummary | null {
  if (!report) return null;
  const reviewObj = isRecord(report.review) ? report.review : null;
  const specObj = reviewObj && isRecord(reviewObj.spec) ? reviewObj.spec : null;
  if (specObj && Array.isArray(specObj.criteria) && specObj.criteria.length > 0) {
    const rows = specObj.criteria.filter(isRecord);
    if (rows.length > 0) {
      const done = rows.filter((row) => asString(row.status).trim().toLowerCase() === "met").length;
      return { done, total: rows.length };
    }
  }
  if (Array.isArray(report.dod_coverage) && report.dod_coverage.length > 0) {
    const rows = report.dod_coverage.filter(isRecord);
    if (rows.length > 0) {
      const done = rows.filter((row) => Array.isArray(row.commits) && row.commits.length > 0).length;
      return { done, total: rows.length };
    }
  }
  return null;
}

function parseScope(
  report: ReportBody | null,
  commitsData: BatchCommits | null | undefined,
  session: Pick<RosterDispatch, "dispatch_id"> | null | undefined,
  role: ReportRole | null,
): ScopeSummary | null {
  if (commitsData && commitsData.commits.length > 0) {
    const mine = session ? commitsData.commits.filter((c) => c.dispatch_id === session.dispatch_id) : [];
    const chosen = role === "developer" && mine.length > 0 ? mine : commitsData.commits;
    const files = new Set<string>();
    for (const commit of chosen) {
      for (const file of commit.files) files.add(file.path);
    }
    return { commits: chosen.length, files: files.size };
  }
  if (!report) return null;
  const sha = asString(report.commit_sha).trim();
  const hasChanged = Array.isArray(report.changed_files);
  const files = hasChanged ? asStrings(report.changed_files).length : 0;
  const validSha = isHexSha(sha);
  if (validSha || (hasChanged && files > 0)) {
    return { commits: validSha ? 1 : null, files };
  }
  return null;
}

function parseDodCoverage(value: unknown): DodCoverageItem[] | null {
  if (!Array.isArray(value)) return null;
  const rows: DodCoverageItem[] = [];
  for (const raw of value) {
    if (!isRecord(raw)) continue;
    const dodItem = raw.dod_item !== undefined && raw.dod_item !== null ? String(raw.dod_item).trim() : "";
    if (!dodItem) continue;
    rows.push({
      dodItem,
      commits: asStrings(raw.commits),
      notCovered: asString(raw.not_covered).trim(),
    });
  }
  return rows;
}

function parseCarriedClosures(value: unknown): CarriedClosureItem[] | null {
  if (!Array.isArray(value)) return null;
  const rows: CarriedClosureItem[] = [];
  for (const raw of value) {
    if (!isRecord(raw)) continue;
    const itemId = raw.item_id !== undefined && raw.item_id !== null ? String(raw.item_id).trim() : "";
    if (!itemId) continue;
    rows.push({
      itemId,
      commits: asStrings(raw.commits),
      notClosed: asString(raw.not_closed).trim(),
    });
  }
  return rows;
}

function parseDeveloperCommits(
  report: ReportBody | null,
  commitsData: BatchCommits | null | undefined,
  session: Pick<RosterDispatch, "dispatch_id"> | null | undefined,
): DeveloperCommitEntry[] | null {
  if (commitsData && session) {
    const matched = commitsData.commits.filter((commit) => commit.dispatch_id === session.dispatch_id);
    if (matched.length > 0) {
      return matched.map((commit) => ({
        sha: commit.sha,
        subject: commit.subject,
        files: commit.files.map((file) => ({
          path: file.path,
          status: file.status,
          added: typeof file.added === "number" ? file.added : null,
          deleted: typeof file.deleted === "number" ? file.deleted : null,
        })),
      }));
    }
  }
  if (!report) return null;
  const rawSha = asString(report.commit_sha).trim();
  const validSha = isHexSha(rawSha);
  const changed = Array.isArray(report.changed_files) ? asStrings(report.changed_files) : null;
  if (!validSha && changed === null) return null;
  if (!validSha && changed !== null && changed.length === 0) return [];
  return [
    {
      sha: validSha ? rawSha : "",
      subject: "",
      files: (changed ?? []).map((path) => ({ path, status: "M", added: null, deleted: null })),
    },
  ];
}

function parseQaDiagnosis(report: ReportBody | null): QaDiagnosisInfo | null {
  if (!report || !isRecord(report.qa_stages) || !isRecord(report.qa_stages.diagnosis)) return null;
  const diag = report.qa_stages.diagnosis;
  const category = asString(diag.category).trim();
  const basis = asString(diag.basis).trim();
  const signals = asStrings(diag.signals);
  if (!category && !basis && signals.length === 0) return null;
  return { category, basis, signals };
}

export function sumCheckDurations(checks: readonly CheckItem[] | null): number | null {
  if (!checks || checks.length === 0) return null;
  let total = 0;
  let count = 0;
  for (const check of checks) {
    if (check.durationSeconds !== null) {
      total += check.durationSeconds;
      count += 1;
    }
  }
  return count > 0 ? total : null;
}

function sessionDurationSeconds(
  session: Partial<Pick<RosterDispatch, "started_at" | "last_event_at">> | null | undefined,
): number | null {
  if (!session?.started_at || !session?.last_event_at) return null;
  const start = Date.parse(session.started_at);
  const end = Date.parse(session.last_event_at);
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return null;
  return (end - start) / 1000;
}

export function formatDurationSeconds(seconds: number): string {
  if (seconds < 1) return `${seconds.toFixed(1)} с`;
  if (seconds < 60) return `${Number.isInteger(seconds) ? seconds : seconds.toFixed(1)} с`;
  if (seconds >= 3600) {
    const hours = Math.floor(seconds / 3600);
    const mins = Math.round((seconds - hours * 3600) / 60);
    return mins > 0 ? `${hours} ч ${mins} мин` : `${hours} ч`;
  }
  const mins = Math.floor(seconds / 60);
  const secs = Math.round(seconds - mins * 60);
  return secs > 0 ? `${mins} мин ${secs} с` : `${mins} мин`;
}

export function parseUnifiedReport(
  roleInput: string,
  purpose: string | null | undefined,
  report: ReportBody | null,
  options: {
    commits?: BatchCommits | null;
    session?: (Pick<RosterDispatch, "dispatch_id" | "branch"> & Partial<Pick<RosterDispatch, "started_at" | "last_event_at">>) | null;
    prUrl?: string;
    prState?: string | null;
  } = {},
): UnifiedReportModel {
  const role = normalizeReportRole(roleInput, purpose);
  const reviewObj = report && isRecord(report.review) ? report.review : null;
  const recommendation = reviewObj ? asString(reviewObj.recommendation).trim() : "";
  const outcome = report ? asString(report.outcome).trim() : "";
  const verdict = recommendation || outcome;
  const verdictSource: UnifiedReportModel["verdictSource"] = recommendation ? "recommendation" : outcome ? "outcome" : "none";

  const standardsObj = reviewObj && isRecord(reviewObj.standards) ? reviewObj.standards : null;
  const specObj = reviewObj && isRecord(reviewObj.spec) ? reviewObj.spec : null;
  const standardsSeverity = standardsObj ? asString(standardsObj.severity).trim() || null : null;
  const specSeverity = specObj ? asString(specObj.severity).trim() || null : null;

  const risks = parseStatusDetail(report?.risks);
  const blockers = parseStatusDetail(report?.blockers);
  const prohibitedChanges = parseStatusDetail(report?.prohibited_changes);
  const checks = parseStructuredChecks(report);
  const checkedItems = parseCheckedItems(report);
  const findings = parseReviewFindings(report);
  const commitPlan = parseCommitPlan(report?.commit_plan);

  const rcObj = report && isRecord(report.root_cause) ? report.root_cause : null;
  const rootCause = rcObj
    ? {
        source: asString(rcObj.source).trim(),
        node: asString(rcObj.node).trim(),
        statement: asString(rcObj.statement).trim(),
      }
    : null;
  const rtObj = report && isRecord(report.red_test) ? report.red_test : null;
  const redTest = rtObj
    ? {
        path: asString(rtObj.path).trim(),
        testId: asString(rtObj.test_id).trim(),
      }
    : null;

  const qaArtifact = parseQaArtifact(report?.qa_artifact);
  const qaDiagnosis = parseQaDiagnosis(report);
  const dodCoverage = parseDodCoverage(report?.dod_coverage);
  const carriedClosures = parseCarriedClosures(report?.carried_item_closure);
  const divergenceJustification =
    report && typeof report.divergence_justification === "string"
      ? report.divergence_justification.trim() || null
      : null;
  const scopeExtObj = report && isRecord(report.scope_extension) ? report.scope_extension : null;
  const scopeExtensionPaths = scopeExtObj && Array.isArray(scopeExtObj.paths) ? asStrings(scopeExtObj.paths) : null;
  const changedFiles = report && Array.isArray(report.changed_files) ? asStrings(report.changed_files) : null;
  const developerCommits = parseDeveloperCommits(report, options.commits, options.session);
  const rawSha = report ? asString(report.commit_sha).trim() : "";
  const commitSha = isHexSha(rawSha) ? rawSha : "";
  const branch = (options.session?.branch ?? "").trim();
  const prUrl = options.prState === "found" && options.prUrl ? options.prUrl : "";

  const hasErrors =
    blockers.status === "present" ||
    prohibitedChanges.status === "present" ||
    (checks?.some((c) => c.result === "fail") ?? false) ||
    (findings?.some((f) => f.severity === "blocker") ?? false) ||
    outcome === "failed" ||
    outcome === "blocked";

  return {
    role,
    verdict,
    verdictSource,
    outcome,
    standardsSeverity,
    specSeverity,
    dod: parseDod(report),
    dodCoverage,
    scope: parseScope(report, options.commits, options.session, role),
    nextAction: report ? asString(report.next_coordinator_action).trim() : "",
    risks,
    blockers,
    prohibitedChanges,
    divergenceJustification,
    carriedClosures,
    scopeExtensionPaths,
    developerCommits,
    changedFiles,
    checks,
    totalDurationSeconds: sumCheckDurations(checks) ?? sessionDurationSeconds(options.session),
    checkedItems,
    findings,
    commitPlan,
    rootCause,
    redTest,
    qaArtifact,
    qaDiagnosis,
    branch,
    commitSha,
    prUrl,
    hasErrors,
  };
}
