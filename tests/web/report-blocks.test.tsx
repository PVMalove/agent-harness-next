import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import { parseArchitectReport } from "../../harness/console/frontend/src/steps/reportModel";
import { ArchitectReportBlock, ReportBlock } from "../../harness/console/frontend/src/steps/ReportBlocks";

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
});
