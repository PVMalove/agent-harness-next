import { act, fireEvent, render, screen } from "@testing-library/react";
import { createElement } from "react";
import { beforeEach, describe, expect, test } from "vitest";
import { App } from "../../harness/console/frontend/src/App";
import { LanguageProvider, stateLabel } from "../../harness/console/frontend/src/i18n";
import { createConsoleClient } from "../../harness/console/frontend/src/ws/client";
import { FakeSocket, ManualClock, screenPage } from "./fake-socket";
import REPORTS from "./fixtures/reports.json";
import { blockingReasons, preflightRows } from "../../harness/console/frontend/src/reports/preflight";
import { defaultBatch } from "../../harness/console/frontend/src/routes/Publish";
import type { PublishEntry } from "../../harness/console/frontend/src/ws/ledger";

const entry = (batch_id: string, reviewed: boolean): PublishEntry => ({
  batch_id,
  ticket: "#1",
  state: "open",
  branch: "feature/x",
  candidate: null,
  target: null,
  integration_ref: null,
  head: null,
  head_matches: null,
  target_in_history: null,
  refusals: [],
  review: reviewed ? { dispatch_id: `d-${batch_id}`, outcome: "completed", has_blockers: false } : null,
  qa: null,
  pr_url: "",
  pr_state: "",
  verdict: "unknown",
});

describe("the Publication batch selector", () => {
  test("defaults to the newest reviewed batch; entries come newest first", () => {
    expect(defaultBatch([entry("b-new", true), entry("b-old", true)])).toBe("b-new");
    expect(defaultBatch([entry("b-new", false), entry("b-mid", true), entry("b-old", true)])).toBe("b-mid");
  });

  test("falls back to the newest batch without a review report", () => {
    expect(defaultBatch([entry("b-new", false), entry("b-old", false)])).toBe("b-new");
    expect(defaultBatch([])).toBeNull();
  });
});

describe("the Publication preflight rows", () => {
  test("name the review and QA outcomes in the UI language, never the raw value", () => {
    const reviewed = { ...entry("b-1", true), qa: { dispatch_id: "d-qa", outcome: "failed", has_blockers: true } };
    const details = preflightRows(reviewed, (state) => stateLabel("ru", state)).map((row) => row.detail);
    expect(details).toContain("d-qa · Сбой");
    expect(details).toContain("d-b-1 · Завершено");
    expect(details.join(" ")).not.toMatch(/completed|failed/);
    const english = preflightRows(reviewed, (state) => stateLabel("en", state)).map((row) => row.detail);
    expect(english).toContain("d-b-1 · Completed");
  });
});

test("a ready verdict with every check ok leaves no reason; a refusal comes first", () => {
  const ok = { dispatch_id: "d", outcome: "completed", has_blockers: false };
  const ready: PublishEntry = { ...entry("b", true), qa: ok, head_matches: true, target_in_history: true, verdict: "ready" };
  expect(blockingReasons(ready)).toEqual([]);
  expect(blockingReasons({ ...ready, verdict: "blocked", refusals: ["tree differs"] })).toEqual(["tree differs", "Release Gate"]);
});

describe("the Publication page in the mockup's order", () => {
  beforeEach(() => FakeSocket.reset());

  function renderPublish() {
    window.location.hash = "#/publish";
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: new ManualClock(), probeHealth: async () => false });
    render(createElement(LanguageProvider, null, createElement(App, { client })));
    const socket = FakeSocket.last;
    act(() => socket.open());
    const body = socket.sent.find((sent) => sent.type === "reports.snapshot")!;
    act(() => socket.reply(screenPage(body.id, "reports.snapshot", JSON.stringify(REPORTS), { cached: false, age: 0 })));
  }

  test("#/publish opens the publication tab of «Отчёты и публикация»: candidates, then the Release candidate", () => {
    renderPublish();
    expect(document.querySelector(".ds-page.ds-fit[data-section=Reports]")).not.toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Отчёты и публикация");
    const selected = screen.getByRole("tab", { selected: true });
    expect(selected.textContent).toContain("Публикация и Release Gate");
    expect(document.querySelector("#reports-updated")!.textContent).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    // The list selects the newest reviewed batch; the other ledger batches follow without a candidate.
    const rows = [...document.querySelectorAll("#publish-candidates .ds-rp-cand")];
    expect(rows.map((row) => [row.getAttribute("data-batch"), row.getAttribute("aria-pressed")])).toEqual([
      ["b-887", "true"],
      ["b-888", "false"],
      ["b-886", "false"],
    ]);
    expect(rows[0]!.textContent).toMatch(/preflight \d\/5/);
    expect(rows[1]!.textContent).toContain("Нет кандидата");
    expect(rows[2]!.textContent).toContain("Архив · PR #1011");
    expect(document.querySelector("#publish-evidence")!.textContent).toContain("4 / 4 базовых");
  });

  // Review of PR #1186: before the first snapshot the page claimed "no batch" and a blocked PR.
  test("before the first snapshot nothing is claimed: no empty list and no human decision", () => {
    window.location.hash = "#/publish";
    const client = createConsoleClient({ url: "ws://127.0.0.1:1/ws", WebSocket: FakeSocket, timers: new ManualClock(), probeHealth: async () => false });
    render(createElement(LanguageProvider, null, createElement(App, { client })));
    act(() => FakeSocket.last.open());
    expect(document.querySelector("main#content")!.textContent).not.toContain("Batch для публикации нет");
    expect(document.querySelector("#publish-candidates")).toBeNull();
    expect(document.querySelector("#publish-decision")).toBeNull();
  });

  test("the candidate card opens the shared drawer with Evidence, Quality and Readiness", () => {
    renderPublish();
    act(() => fireEvent.click(screen.getByRole("button", { name: "Карточка кандидата" })));
    const drawer = screen.getByRole("dialog", { name: /Кандидат · #887/ });
    expect([...drawer.querySelectorAll("[role=tab]")].map((tab) => tab.textContent)).toEqual(["Evidence", "Качество", "Готовность"]);
  });

  test("Release candidate: the gate facts, five preflight rows, the reasons and the human decision", () => {
    renderPublish();
    expect(document.querySelector("#publish-candidate h2")!.textContent).toContain("Release candidate · #887");
    expect(document.querySelector("#publish-verdict")!.getAttribute("data-verdict")).toBe("blocked");
    expect(document.querySelector("#publish-gate")!.textContent).toContain("QAСбой");
    expect(document.querySelectorAll("#publish-preflight [data-check]")).toHaveLength(5);
    expect(document.querySelectorAll("#publish-why li")).toHaveLength(3);
    const decision = document.querySelector("#publish-decision")!;
    expect(decision.getAttribute("data-state")).toBe("blocked");
    expect(decision.textContent).toContain("PR не готов к созданию");
    expect([...decision.querySelectorAll("button")].map((item) => item.id)).toEqual(["publish-copy-checklist", "publish-to-reports", "publish-to-timeline"]);
    expect(decision.querySelector(".decision-panel, #decisions")).toBeNull();
  });

  test("a batch without a review report has no candidate and no invented preflight", () => {
    renderPublish();
    act(() => fireEvent.click(document.querySelector('#publish-candidates [data-batch="b-888"]') as HTMLElement));
    expect(document.querySelector("#publish-verdict")!.textContent).toBe("Нет кандидата");
    expect(document.querySelector("#publish-open-candidate")).toBeNull();
    expect(document.querySelectorAll("#publish-preflight [data-check]")).toHaveLength(0);
    expect(document.querySelector("#publish-why")!.textContent).toContain("на этапе Architect");
  });

  test("the cross-links open the batch's reports and its chronology", () => {
    renderPublish();
    act(() => fireEvent.click(document.querySelector("#publish-to-reports") as HTMLElement));
    expect(screen.getByRole("tab", { selected: true }).textContent).toContain("Отчёты ролей");
    expect((document.querySelector("#report-batch") as HTMLSelectElement).value).toBe("b-887");
    expect([...document.querySelectorAll("#report-list [data-stage]")].map((row) => row.getAttribute("data-stage"))).toEqual(["d-qa", "d-wip", "d-rev", "d-dev"]);
    act(() => fireEvent.click(document.querySelector("#report-to-publish") as HTMLElement));
    act(() => fireEvent.click(document.querySelector("#publish-to-timeline") as HTMLElement));
    expect(screen.getByRole("tab", { selected: true }).textContent).toContain("Evidence и хронология");
    expect((document.querySelector("#timeline-batch") as HTMLSelectElement).value).toBe("b-887");
  });
});
