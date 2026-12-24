import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { parseArchitectReport, parseDeveloperReport, parseReviewReport } from "../../harness/console/frontend/src/steps/reportModel";
import { ArchitectReportBlock, DeveloperReportBlock, ReportBlock, ReviewReportBlock } from "../../harness/console/frontend/src/steps/ReportBlocks";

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

  test("renders commit_plan entries with collapsed file chevrons, 8 sections, and collapsed raw report text", () => {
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

    const raw = root.querySelector("details[data-raw-report='true']") as HTMLDetailsElement;
    expect(raw.open).toBe(false);
    expect(raw.querySelector("summary")!.textContent).toContain("Сырой текст отчёта");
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
    expect(rows[1]!.textContent).not.toContain("undefined");
    const conclusion = container.querySelector('details[data-review-conclusion="true"]') as HTMLDetailsElement;
    expect(conclusion.open).toBe(false);
    expect(conclusion.textContent).toContain("accept");
    expect(conclusion.textContent).toContain("Run QA gate");
  });
});
