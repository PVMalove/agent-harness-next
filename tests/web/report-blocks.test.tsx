import { render } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { LanguageProvider } from "../../harness/console/frontend/src/i18n";
import {
  formatDurationSeconds,
  parseCheckedItems,
  parseReviewFindings,
  parseStatusDetail,
  parseStructuredChecks,
  parseUnifiedReport,
  relativeToWorktree,
} from "../../harness/console/frontend/src/steps/reportModel";
import { ReportBlock } from "../../harness/console/frontend/src/steps/ReportBlocks";

function renderWithLang(node: React.ReactElement, lang: "ru" | "en" = "ru") {
  window.localStorage.setItem("harness-console-lang", lang);
  return render(<LanguageProvider>{node}</LanguageProvider>);
}

describe("Structured report model (no regexes, no invented defaults)", () => {
  test("relativeToWorktree strips absolute worktree roots literally", () => {
    expect(
      relativeToWorktree(
        "/home/user/repo/.harness/.sandboxes/worktrees/wt-1/src/app.ts",
        "/home/user/repo/.harness/.sandboxes/worktrees/wt-1",
      ),
    ).toBe("src/app.ts");
    expect(relativeToWorktree("src/app.ts", "issue-885-x")).toBe("src/app.ts");
    expect(
      relativeToWorktree(
        "cat /repo/wt/harness/a.py",
        "/repo/wt/",
      ),
    ).toBe("cat harness/a.py");
  });

  test("distinguishes missing status from explicit none and present", () => {
    expect(parseStatusDetail(undefined)).toEqual({ status: "missing", details: "" });
    expect(parseStatusDetail("none")).toEqual({ status: "missing", details: "" });
    expect(parseStatusDetail({ status: "none", details: "" })).toEqual({ status: "none", details: "" });
    expect(parseStatusDetail({ status: "present", details: "WAL active" })).toEqual({
      status: "present",
      details: "WAL active",
    });
  });

  test("never parses file:line from finding evidence using regexes", () => {
    const findings = parseReviewFindings({
      review: {
        standards: {
          severity: "none",
          findings: [
            {
              severity: "info",
              summary: "Unused prop",
              evidence: "harness/console/frontend/src/harness/MaintenanceTab.tsx:149",
            },
          ],
        },
        spec: {
          severity: "none",
          findings: [
            {
              severity: "warning",
              summary: "Check line",
              evidence: "seen",
              file: "src/view.tsx",
              line: 15,
            },
          ],
        },
      },
    });
    expect(findings).toHaveLength(2);
    expect(findings![0]!.file).toBe("");
    expect(findings![0]!.line).toBeNull();
    expect(findings![1]!.file).toBe("src/view.tsx");
    expect(findings![1]!.line).toBe(15);
  });

  test("distinguishes null (no data) from empty arrays (no issues / 0 items)", () => {
    expect(parseStructuredChecks({})).toBeNull();
    expect(parseStructuredChecks({ checks_run: [] })).toEqual([]);
    expect(parseCheckedItems({})).toBeNull();
    expect(parseCheckedItems({ checked_items: [] })).toEqual([]);
    expect(parseReviewFindings({})).toBeNull();
    expect(parseReviewFindings({ review: { standards: { findings: [] }, spec: { findings: [] } } })).toEqual([]);
  });

  test("formats check durations concisely", () => {
    expect(formatDurationSeconds(0.4)).toBe("0.4 с");
    expect(formatDurationSeconds(34)).toBe("34 с");
    expect(formatDurationSeconds(75)).toBe("1 мин 15 с");
  });
});

describe("Unified ReportBlock UI", () => {
  test("renders open Вывод and 3 collapsed folds with right-side summaries and no raw report text", () => {
    const sha = "a".repeat(64);
    const report = {
      role: "code-review",
      outcome: "completed",
      next_coordinator_action: "Hand candidate ba073389 to qa.",
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      prohibited_changes: { status: "none", details: "" },
      checks_run: [
        { command: "make lint", result: "pass", evidence: "ok", duration_seconds: 7.6 },
        { command: "make web-e2e", result: "not_run", evidence: "skipped", not_run_reason: "offline" },
      ],
      review: {
        recommendation: "accept",
        standards: {
          severity: "none",
          findings: [
            { severity: "info", summary: "Unused prop", evidence: "info note", file: "src/Tab.tsx", line: 149 },
          ],
        },
        spec: {
          severity: "none",
          criteria: [
            { criterion: "Criterion 1", status: "met", evidence: "verified in test" },
            { criterion: "Criterion 2", status: "met", evidence: "verified in e2e" },
          ],
          findings: [],
        },
      },
      qa_artifact: { path: `qa-artifacts/${sha}.log`, sha256: sha },
      output: "RAW-SECRET-MARKDOWN-DO-NOT-RENDER",
    };
    const commits = {
      commits: [
        {
          sha: "1111111",
          subject: "feat: one",
          dispatch_id: "d-dev",
          files: [{ path: "a.ts", status: "M", added: 1, deleted: 0 }],
        },
        {
          sha: "2222222",
          subject: "feat: two",
          dispatch_id: "d-dev",
          files: [
            { path: "a.ts", status: "M", added: 2, deleted: 1 },
            { path: "b.ts", status: "A", added: 5, deleted: 0 },
          ],
        },
      ],
    } as never;

    const { container } = renderWithLang(
      <ReportBlock role="code-review" report={report} commits={commits} session={{ dispatch_id: "d-rev", branch: "feature/x" }} />,
    );

    expect(container.textContent).not.toContain("RAW-SECRET-MARKDOWN-DO-NOT-RENDER");
    expect(container.querySelector("details[data-raw-report]")).toBeNull();

    const summary = container.querySelector('[data-report-section="summary"]')!;
    expect(summary.textContent).toContain("accept");
    expect(summary.textContent).toContain("standards: none");
    expect(summary.textContent).toContain("spec: none");
    expect(summary.textContent).toContain("DoD: 2/2");
    expect(summary.textContent).toContain("2 коммитов · 2 файлов");
    expect(summary.textContent).toContain("Hand candidate ba073389 to qa.");
    expect(summary.querySelector('[data-status-field="risks"]')!.getAttribute("data-status")).toBe("none");
    expect(summary.querySelector('[data-status-field="blockers"]')!.getAttribute("data-status")).toBe("none");
    expect(summary.querySelector('[data-status-field="prohibited"]')!.getAttribute("data-status")).toBe("none");

    const checksFold = container.querySelector('details[data-report-section="checks"]') as HTMLDetailsElement;
    expect(checksFold.open).toBe(false);
    expect(checksFold.querySelector(".ds-aa-fold-meta")!.textContent).toBe("1 пройдено · 1 не запускалась · 7.6 с");
    expect(checksFold.textContent).toContain("7.6 с");
    expect(checksFold.textContent).toContain("offline");

    const checkedFold = container.querySelector('details[data-report-section="checked"]') as HTMLDetailsElement;
    expect(checkedFold.open).toBe(false);
    expect(checkedFold.querySelector(".ds-aa-fold-meta")!.textContent).toBe("2 из 2");

    const findingsFold = container.querySelector('details[data-report-section="findings"]') as HTMLDetailsElement;
    expect(findingsFold.open).toBe(false);
    expect(findingsFold.querySelector(".ds-aa-fold-meta")!.textContent).toBe("1 · info");
    expect(findingsFold.querySelector(".ds-aa-floc")!.textContent).toBe("src/Tab.tsx:149");
  });

  test("keeps blockers, failed checks, and blocker findings collapsed by default across all roles", () => {
    const report = {
      role: "code-review",
      outcome: "failed",
      checks_run: [{ command: "make test", result: "fail", evidence: "assertion error" }],
      risks: { status: "present", details: "Potential regression" },
      blockers: { status: "present", details: "CI red" },
      prohibited_changes: { status: "present", details: "Edited locked vendor file" },
      review: {
        recommendation: "retry",
        standards: {
          severity: "blocker",
          findings: [{ severity: "blocker", summary: "Broken API", evidence: "details" }],
        },
        spec: {
          severity: "none",
          findings: [],
        },
      },
      next_coordinator_action: "Return to developer.",
    };

    const { container } = renderWithLang(<ReportBlock role="code-review" report={report} />);
    const details = [...container.querySelectorAll("details")] as HTMLDetailsElement[];
    expect(details.length).toBeGreaterThan(0);
    expect(details.every((el) => !el.open)).toBe(true);
    expect(container.querySelector('details[data-status-expanded="risks"]')!.textContent).toContain("Potential regression");
    expect(container.querySelector('details[data-status-expanded="blockers"]')!.textContent).toContain("CI red");
    expect(container.querySelector('details[data-status-expanded="prohibited"]')!.textContent).toContain("Edited locked vendor file");
  });

  test("handles legacy reports without new optional fields and separates нет данных from нет замечаний", () => {
    const legacy = {
      role: "developer",
      outcome: "completed",
      risks: { status: "none", details: "" },
      blockers: { status: "none", details: "" },
      next_coordinator_action: "Run review.",
    };
    const { container } = renderWithLang(<ReportBlock role="developer" report={legacy} />);
    expect(container.querySelector('[data-status-field="risks"]')!.textContent).toContain("нет");
    expect(container.querySelector('[data-status-field="prohibited"]')!.textContent).toContain("нет данных");
    expect(container.querySelector('details[data-report-section="commits"] .ds-aa-fold-meta')!.textContent).toBe("нет данных");
    expect(container.querySelector('details[data-report-section="checks"] .ds-aa-fold-meta')!.textContent).toBe("нет данных");
    expect(container.querySelector('details[data-report-section="dod"] .ds-aa-fold-meta')!.textContent).toBe("нет данных");

    const cleanReview = {
      role: "code-review",
      outcome: "completed",
      review: {
        recommendation: "accept",
        standards: { severity: "clean", findings: [] },
        spec: { severity: "clean", findings: [] },
      },
    };
    const clean = renderWithLang(<ReportBlock role="code-review" report={cleanReview} />);
    expect(clean.container.querySelector('details[data-report-section="findings"] .ds-aa-fold-meta')!.textContent).toBe("нет замечаний");
    expect(clean.container.querySelector('[data-empty-kind="no-issues"]')!.textContent).toBe("нет замечаний");

    const model = parseUnifiedReport("qa", null, null);
    expect(model.checks).toBeNull();
    expect(model.checkedItems).toBeNull();
    expect(model.findings).toBeNull();
  });

  test("renders role-tailored Architect, Developer, and QA layouts with all blocks collapsed by default and QA test durations", () => {
    const arch = renderWithLang(
      <ReportBlock
        role="architect"
        report={{
          role: "architect",
          outcome: "completed",
          commit_plan: [
            { id: "c1", summary: "Shared validator", covers: [1], expected_paths: ["src/validators.ts"] },
            { id: "c2", summary: "Tests", covers: [2], expected_paths: ["tests/app.test.ts"] },
          ],
          checked_items: [{ title: "No raw text", status: "pass", details: "verified" }],
          scope_extension: { paths: ["harness/console/frontend/**"], reason: "UI redesign" },
          prohibited_changes: { status: "none", details: "" },
          risks: { status: "present", details: "Legacy reports omit new fields" },
          blockers: { status: "none", details: "" },
          next_coordinator_action: "Hand brief to Developer.",
          output: "ARCH-RAW-HIDDEN",
        }}
      />,
    );
    expect(arch.container.textContent).not.toContain("ARCH-RAW-HIDDEN");
    expect([...arch.container.querySelectorAll("details")].every((el) => !(el as HTMLDetailsElement).open)).toBe(true);
    expect(arch.container.querySelector('details[data-commit-plan="true"]')).not.toBeNull();
    expect(arch.container.querySelector('details[data-report-section="boundaries"]')).not.toBeNull();
    expect(arch.container.querySelector('details[data-report-section="risks"]')).not.toBeNull();

    const dev = renderWithLang(
      <ReportBlock
        role="developer"
        commits={
          {
            commits: [
              {
                sha: "a1b2c3d4",
                subject: "feat: split c3",
                dispatch_id: "d-dev",
                files: [
                  { path: "src/a.ts", status: "M", added: 18, deleted: 4 },
                  { path: "src/b.ts", status: "A", added: 42, deleted: 0 },
                ],
              },
            ],
          } as never
        }
        session={{ dispatch_id: "d-dev", branch: "feature/x" }}
        report={{
          role: "developer",
          outcome: "completed",
          commit_sha: "a1b2c3d4",
          changed_files: ["src/a.ts", "src/b.ts"],
          checks_run: [{ command: "make web-test", result: "pass", evidence: "ok", duration_seconds: 30 }],
          dod_coverage: [{ dod_item: 1, commits: ["a1b2c3d4"] }],
          divergence_justification: "Split c3 into two commits for independent checks",
          carried_item_closure: [{ item_id: "item-1", commits: ["a1b2c3d4"] }],
          risks: { status: "none", details: "" },
          blockers: { status: "none", details: "" },
          next_coordinator_action: "Send to Review.",
          output: "DEV-RAW-HIDDEN",
        }}
      />,
    );
    expect(dev.container.textContent).not.toContain("DEV-RAW-HIDDEN");
    expect([...dev.container.querySelectorAll("details")].every((el) => !(el as HTMLDetailsElement).open)).toBe(true);
    const devCommits = dev.container.querySelector('details[data-report-section="commits"]') as HTMLDetailsElement;
    expect(devCommits.open).toBe(false);
    expect(devCommits.querySelector(".ds-aa-fold-meta")!.textContent).toContain("+60 −4");
    expect(devCommits.querySelector(".ds-aa-rln-count")!.textContent).toBe("Файлов: 2");
    expect(devCommits.querySelector(".ds-aa-add")!.textContent).toBe("+60");
    expect(devCommits.querySelector(".ds-aa-del")!.textContent).toBe("−4");
    expect(dev.container.querySelector('details[data-report-section="deviation"]')!.textContent).toContain("Split c3");
    expect(dev.container.querySelector('details[data-report-section="carried-closures"]')!.textContent).toContain("исправлено");

    const qa = renderWithLang(
      <ReportBlock
        role="qa"
        report={{
          role: "qa",
          outcome: "failed",
          checks_run: [
            { command: "make lint", result: "pass", evidence: "ok", duration_seconds: 3 },
            { command: "make web-e2e", result: "fail", evidence: "focus ring missing", duration_seconds: 12 },
            { command: "make docs", result: "not_run", evidence: "stopped", not_run_reason: "gate stopped" },
          ],
          checked_items: [
            { title: "Keyboard focus", status: "unmet", details: "missing on summary" },
            { title: "Legacy readable", status: "met", details: "ok" },
          ],
          qa_stages: {
            stages: [],
            failed_stage: "gate",
            code_checks_started: "started",
            diagnosis: { category: "code_test", basis: "Playwright focus assertion failed", signals: ["a11y"] },
          },
          risks: { status: "none", details: "" },
          blockers: { status: "present", details: "a11y failed" },
          next_coordinator_action: "Return to Developer.",
          output: "QA-RAW-HIDDEN",
        }}
      />,
    );
    expect(qa.container.textContent).not.toContain("QA-RAW-HIDDEN");
    expect([...qa.container.querySelectorAll("details")].every((el) => !(el as HTMLDetailsElement).open)).toBe(true);
    expect(qa.container.querySelector('[data-report-badge="duration"]')!.textContent).toBe("время: 15 с");
    expect(qa.container.querySelector('details[data-report-section="failed-checks"] .ds-aa-fold-meta')!.textContent).toBe("1 · 12 с");
    expect(qa.container.querySelector('details[data-report-section="checks"] .ds-aa-fold-meta')!.textContent).toBe("1 · 3 с");
    expect(qa.container.querySelector('details[data-report-section="not-run-checks"]')!.textContent).toContain("gate stopped");
    expect(qa.container.querySelector('[data-qa-diagnosis="true"]')!.textContent).toContain("Playwright focus assertion failed");
  });

  test("renders structured commit_plan, root_cause, and red_test when present without raw text", () => {
    const { container } = renderWithLang(
      <ReportBlock
        role="diagnostician"
        report={{
          role: "diagnostician",
          outcome: "completed",
          root_cause: { source: "diagnosed", node: "qa_lane.py", statement: "Missing guard" },
          red_test: { path: "tests/test_qa.py", test_id: "test_guard" },
          commit_plan: [{ id: "c1", summary: "Add guard", covers: [1], expected_paths: ["harness/qa_lane.py"] }],
          checked_items: [{ title: "Repro confirmed", status: "pass", details: "failed as expected" }],
          risks: { status: "none", details: "" },
          blockers: { status: "none", details: "" },
          next_coordinator_action: "Confirm cause.",
          output: "HIDDEN-RAW-OUTPUT",
        }}
      />,
    );
    expect(container.textContent).not.toContain("HIDDEN-RAW-OUTPUT");
    expect(container.querySelector("[data-diag-root-cause]")!.textContent).toContain("Missing guard");
    expect(container.querySelector("[data-diag-red-test]")!.textContent).toContain("test_guard");
    expect(container.querySelector("[data-commit-plan-entry='c1']")).not.toBeNull();
    expect(container.querySelector('details[data-report-section="checked"] .ds-aa-fold-meta')!.textContent).toBe("1 из 1");
  });
});
