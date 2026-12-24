import { fireEvent, render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import {
  extractQaArtifactSha256,
  parseArchitectReport,
  parseDeveloperReport,
  parseQaReport,
  parseReviewReport,
} from "../../harness/console/frontend/src/steps/reportModel";
import {
  ArchitectReportBlock,
  DeveloperReportBlock,
  DiagnosticianReportBlock,
  PublishReportBlock,
  QaReportBlock,
  ReportBlock,
  ReviewReportBlock,
  VerificationReportBlock,
} from "../../harness/console/frontend/src/steps/ReportBlocks";

const ARCHITECT_REPORT = {
  role: "architect",
  outcome: "completed",
  commit_plan: [
    {
      id: "c1-roles",
      summary: "Add role icons and colors",
      covers: [5],
      expected_paths: ["harness/console/kernel/brand.py", "harness/console/tui/icons.py"],
    },
    {
      id: "c2-shell",
      summary: "Rename Outcome to Report",
      covers: [1, 2],
      expected_paths: ["harness/console/frontend/src/steps/SessionTabs.tsx"],
    },
  ],
  checks_run: [
    { command: "pytest tests/console/test_console_icons.py", result: "pass", evidence: "ok" },
  ],
  risks: { status: "present", details: "Contrast adjustment required" },
  blockers: { status: "none", details: "" },
  output: [
    "## Вывод",
    "Adopt Variant B raised blocks.",
    "",
    "## Рассмотренные варианты",
    "Option A vs Option B.",
    "",
    "## Выбранная архитектура и контракты",
    "Split reportModel.ts and ReportBlocks.tsx.",
    "",
    "## Компромиссы и риски",
    "Keep wire schema unchanged.",
    "",
    "## Покрытие DoD",
    "DoD 1-6 covered.",
    "",
    "## Первые швы TDD",
    "Start with pure parser tests.",
    "",
    "## Проверки архитектора",
    "Verified contrast ratio.",
  ].join("\n"),
};

function renderWithLang(node: React.ReactElement, lang: "ru" | "en" = "ru") {
  window.localStorage.setItem("harness-console-lang", lang);
  return render(<LanguageProvider>{node}</LanguageProvider>);
}

describe("Architect Report parser and Variant B block", () => {
  test("parses all 8 sections for RU and EN headings and handles partial output", () => {
    const ru = parseArchitectReport(ARCHITECT_REPORT);
    expect(ru.sections.map((s) => s.id)).toEqual([
      "conclusion",
      "options",
      "architecture",
      "tradeoffs",
      "dod",
      "tdd",
      "checks",
      "risks",
    ]);
    expect(ru.sections[0]!.body).toContain("Adopt Variant B");
    expect(ru.sections[6]!.items[0]).toContain("pytest");
    expect(ru.sections[7]!.items[0]).toContain("Contrast adjustment required");
    expect(ru.commitPlan).toHaveLength(2);
    expect(ru.commitPlan[0]!.expectedPaths).toEqual([
      "harness/console/kernel/brand.py",
      "harness/console/tui/icons.py",
    ]);

    const enPartial = parseArchitectReport({
      commit_plan: [{ id: "c1", summary: "Only plan", covers: [1], expected_paths: ["a.py"] }],
      risks: { status: "none", details: "" },
      output: "## Conclusion\nShort conclusion.\n\n## First TDD seams\nSeam A.",
    });
    expect(enPartial.sections).toHaveLength(8);
    expect(enPartial.sections.find((s) => s.id === "conclusion")!.body).toBe("Short conclusion.");
    expect(enPartial.sections.find((s) => s.id === "dod")!.items).toEqual(["DoD 1 → c1"]);
    expect(enPartial.sections.find((s) => s.id === "tdd")!.body).toBe("Seam A.");
    expect(enPartial.sections.find((s) => s.id === "risks")!.items).toEqual(["none"]);
  });

  test("renders commit_plan entries with collapsed file chevrons, 8 sections, and no raw report text", () => {
    const { container } = renderWithLang(<ArchitectReportBlock report={ARCHITECT_REPORT} />);
    const root = container.querySelector('.ds-aa-report[data-report-role="architect"]')!;
    expect(root).not.toBeNull();
    const entries = root.querySelectorAll("[data-commit-plan-entry]");
    expect(entries).toHaveLength(2);
    const filesFold = root.querySelector('details[data-commit-plan-files="c1-roles"]') as HTMLDetailsElement;
    expect(filesFold.open).toBe(false);
    expect(filesFold.querySelector("summary .ds-aa-chev")).not.toBeNull();
    expect(filesFold.querySelector("summary")!.textContent).toContain("Файлов: 2");
    expect(filesFold.querySelectorAll("li")).toHaveLength(2);

    const sections = root.querySelectorAll("details[data-arch-section]");
    expect(sections).toHaveLength(8);
    for (const section of sections) {
      expect((section as HTMLDetailsElement).open).toBe(false);
      expect(section.querySelector("summary .ds-aa-chev")).not.toBeNull();
    }

    expect(root.querySelector("details[data-raw-report='true']")).toBeNull();
  });

  test("keeps step text visible when structured reports.report is unavailable", () => {
    const { container } = renderWithLang(<ReportBlock role="developer" report={null} stepText="Готово" />);
    expect(container.querySelector(".ds-aa-report-plain .ds-aa-step-text")!.textContent).toBe("Готово");
    expect(container.querySelector("details[data-raw-report='true']")).toBeNull();
  });

  test("renders Developer KPI chips, collapsible commits with A/M paths, and explicit Risks/Blockers cards", () => {
    const report = {
      role: "developer",
      outcome: "completed",
      commit_sha: "abcdef1234567890",
      changed_files: ["harness/console/frontend/src/steps/ReportBlocks.tsx"],
      checks_run: [
        { command: "vitest", result: "pass", evidence: "ok" },
        { command: "pytest", result: "fail", evidence: "1 failed" },
      ],
      risks: { status: "none", details: "" },
      blockers: { status: "present", details: "Need approval for schema" },
      output: "Done",
    };
    const commitsData = {
      commits: [
        {
          sha: "abcdef1234567890",
          subject: "feat: update report",
          dispatch_id: "d-dev",
          files: [
            { path: "harness/console/frontend/src/steps/ReportBlocks.tsx", status: "A", added: 120, deleted: 0 },
            { path: "harness/console/frontend/src/steps/SessionTabs.tsx", status: "M", added: 10, deleted: 4 },
          ],
        },
      ],
    } as never;
    const model = parseDeveloperReport(report, commitsData, { dispatch_id: "d-dev" });
    expect(model.commitCount).toBe(1);
    expect(model.fileCount).toBe(2);
    expect(model.addedLines).toBe(130);
    expect(model.deletedLines).toBe(4);
    expect(model.checksPassed).toBe(1);
    expect(model.checksTotal).toBe(2);

    const { container } = renderWithLang(
      <DeveloperReportBlock report={report} commits={commitsData} session={{ dispatch_id: "d-dev" }} />,
    );
    expect(container.querySelectorAll(".ds-aa-rkpi")).toHaveLength(5);
    const fold = container.querySelector('details[data-dev-commit="abcdef1234567890"]') as HTMLDetailsElement;
    expect(fold.open).toBe(false);
    expect(fold.querySelector('[data-status="A"] .ds-aa-gst-A')!.textContent).toBe("A");
    expect(fold.querySelector('[data-status="M"] .ds-aa-gst-M')!.textContent).toBe("M");
    expect(fold.querySelector('[data-status="A"] .ds-aa-path')!.textContent).toBe("…/steps/ReportBlocks.tsx");
    expect(container.querySelector('[data-status-card="risks"]')!.getAttribute("data-status")).toBe("none");
    expect(container.querySelector('[data-status-card="risks"]')!.textContent).toContain("нет");
    const blockers = container.querySelector('[data-status-card="blockers"]')!;
    expect(blockers.getAttribute("data-status")).toBe("present");
    expect(blockers.textContent).toContain("Need approval for schema");
  });

  test("renders Code Review compact single-line findings and collapsible Conclusion", () => {
    const report = {
      role: "code-review",
      outcome: "completed",
      recommendation: "accept",
      next_coordinator_action: "Run QA gate",
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      review: {
        standards: {
          verdict: "pass",
          summary: "Clean code",
          findings: [
            { severity: "warn", summary: "Extract helper", evidence: "src/app.ts:42 repeated logic" },
          ],
        },
        spec: {
          verdict: "pass",
          summary: "Matches DoD",
          findings: [
            { severity: "info", summary: "Consider tooltip", file: "src/view.tsx", line: 15 },
          ],
        },
      },
      output: "## Conclusion\nReady for QA.",
    };
    const model = parseReviewReport(report);
    expect(model.findings).toHaveLength(2);
    expect(model.findings[0]!.location).toBe("src/app.ts:42");
    expect(model.findings[1]!.location).toBe("src/view.tsx:15");

    const { container } = renderWithLang(<ReviewReportBlock report={report} />);
    const rows = container.querySelectorAll(".ds-aa-finding");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.getAttribute("data-severity")).toBe("warn");
    expect(rows[0]!.getAttribute("data-axis")).toBe("standards");
    expect(rows[0]!.querySelector(".ds-aa-floc")!.textContent).toBe("src/app.ts:42");
    expect(rows[0]!.querySelector(".ds-aa-floc")!.getAttribute("title")).toBe("src/app.ts:42");
    expect(rows[1]!.textContent).not.toContain("undefined");
    const conclusion = container.querySelector('details[data-review-conclusion="true"]') as HTMLDetailsElement;
    expect(conclusion.open).toBe(false);
    expect(conclusion.textContent).toContain("accept");
    expect(container.querySelector(".ds-aa-rnext")!.textContent).toContain("Run QA gate");
    expect(container.querySelector("details[data-raw-report='true']")).toBeNull();
  });

  test("reads axis severity, nested review.recommendation, shortLocation, and spec criteria", () => {
    const report = {
      role: "code-review",
      outcome: "completed",
      review: {
        recommendation: "accept",
        standards: {
          severity: "none",
          findings: [
            { severity: "info", summary: "Unused prop", evidence: "harness/console/frontend/src/harness/MaintenanceTab.tsx:149" },
          ],
        },
        spec: {
          severity: "none",
          criteria: [
            { criterion: "Criterion A", status: "met", evidence: "ok" },
            { criterion: "Criterion B", status: "unverified", evidence: "pending" },
          ],
          findings: [],
        },
      },
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      output: "All good.",
    };
    const { container } = renderWithLang(<ReviewReportBlock report={report} />);
    const summary = container.querySelector("[data-review-summary]")!;
    expect(summary.textContent).toContain("accept");
    expect(summary.textContent).toContain("none");
    expect(summary.textContent).not.toContain("standards—");
    const loc = container.querySelector(".ds-aa-floc")!;
    expect(loc.textContent).toBe("…/harness/MaintenanceTab.tsx:149");
    expect(loc.getAttribute("title")).toBe("harness/console/frontend/src/harness/MaintenanceTab.tsx:149");
    const criteria = container.querySelector('details[data-review-criteria="true"]') as HTMLDetailsElement;
    expect(criteria.open).toBe(false);
    expect(criteria.querySelector("summary")!.textContent).toContain("1/2");
    expect(criteria.querySelectorAll(".ds-aa-criterion")).toHaveLength(2);
    expect(container.querySelector("details[data-raw-report='true']")).toBeNull();
  });

  test("renders QA progress bar, counts, All/Failed/Skipped filter, sha256 link, and collapsed stages", () => {
    const sha = "a".repeat(64);
    const report = {
      role: "qa",
      outcome: "failed",
      qa_stages: {
        stages: [
          { stage_id: "lint", result: "pass", exit_code: 0, duration_seconds: 1.2, diagnostics: "clean" },
          { stage_id: "pytest", result: "fail", exit_code: 1, duration_seconds: 4.5, diagnostics: "1 failed" },
          { stage_id: "e2e", result: "not_run", diagnostics: "skipped offline" },
        ],
      },
      risks: { status: "none", details: "" },
      blockers: { status: "present", details: "pytest failed" },
      output: `full sanitised output: /tmp/qa-artifacts/${sha}.log (sha256:${sha})`,
    };
    expect(extractQaArtifactSha256(report.output)).toBe(sha);
    const model = parseQaReport(report);
    expect([model.passed, model.failed, model.skipped]).toEqual([1, 1, 1]);

    const { container } = renderWithLang(<QaReportBlock report={report} />);
    expect(container.querySelector(".ds-aa-qa-bar")).not.toBeNull();
    expect(container.querySelector('[data-qa-count="pass"]')!.textContent).toBe("pass 1");
    expect(container.querySelector('[data-qa-count="fail"]')!.textContent).toBe("fail 1");
    expect(container.querySelector('[data-qa-count="skip"]')!.textContent).toBe("skip 1");
    const link = container.querySelector('a[data-qa-artifact]') as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("#/reports");
    expect(link.textContent).toBe(`sha256:${sha.slice(0, 12)}`);
    expect(link.getAttribute("title")).toBe(`sha256:${sha}`);

    const stages = container.querySelectorAll("details[data-qa-stage]");
    expect(stages).toHaveLength(3);
    for (const s of stages) expect((s as HTMLDetailsElement).open).toBe(false);

    fireEvent.click(container.querySelector('[data-qa-filter-btn="fail"]')!);
    expect(container.querySelectorAll("details[data-qa-stage]")).toHaveLength(1);
    expect(container.querySelector('details[data-qa-stage="pytest"]')).not.toBeNull();
    fireEvent.click(container.querySelector('[data-qa-filter-btn="skip"]')!);
    expect(container.querySelectorAll("details[data-qa-stage]")).toHaveLength(1);
    expect(container.querySelector('details[data-qa-stage="e2e"]')).not.toBeNull();
  });

  test("renders structured Diagnostician, Verification, and Publish report blocks", () => {
    const diag = renderWithLang(
      <DiagnosticianReportBlock
        report={{
          role: "diagnostician",
          root_cause: { source: "runtime", node: "qa_lane.py:693", statement: "Regex missed uppercase" },
          red_test: { path: "tests/console/test_qa.py", test_id: "test_artifact_regex" },
          commit_plan: [{ id: "c1", summary: "Fix regex", covers: [1], expected_paths: ["qa_lane.py"] }],
          risks: { status: "none", details: "" },
          blockers: { status: "none", details: "" },
          output: "Root cause confirmed",
        }}
      />,
    );
    expect(diag.container.querySelector("[data-diag-root-cause]")!.textContent).toContain("Regex missed uppercase");
    expect(diag.container.querySelector("[data-diag-red-test]")!.textContent).toContain("test_artifact_regex");
    expect(diag.container.querySelector("[data-commit-plan-entry='c1']")).not.toBeNull();

    const ver = renderWithLang(
      <VerificationReportBlock
        report={{
          role: "verification",
          commit_sha: "1234567890abcdef",
          checks_run: [{ command: "make verify", result: "pass", evidence: "all ok" }],
          risks: { status: "none", details: "" },
          blockers: { status: "none", details: "" },
          output: "Verified",
        }}
      />,
    );
    expect(ver.container.querySelector("[data-verification-checks] details")).not.toBeNull();
    expect(ver.container.textContent).toContain("12345678");

    const pub = renderWithLang(
      <PublishReportBlock
        report={{
          role: "publish",
          commit_sha: "fedcba9876543210",
          branch: "feature/issue-1616",
          checks_run: [{ command: "qa", result: "pass", evidence: "accepted" }],
          changed_files: ["a.ts", "b.ts"],
          risks: { status: "none", details: "" },
          blockers: { status: "none", details: "" },
          output: "Published",
        }}
        prState="found"
        prUrl="https://github.com/PVMalove/agent-harness-next/pull/1616"
      />,
    );
    const pr = pub.container.querySelector('a[data-publish-pr="true"]') as HTMLAnchorElement;
    expect(pr.getAttribute("href")).toBe("https://github.com/PVMalove/agent-harness-next/pull/1616");
    expect((pub.container.querySelector('details[data-publish-files="true"]') as HTMLDetailsElement).open).toBe(false);
  });
});
