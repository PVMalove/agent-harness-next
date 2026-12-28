/* The «Review benchmark» route (ADR 0055) over the fixtures of the server: the runs with the
   metrics of the selected one, a stale and an unreadable run, and the comparison, which shows no
   number once the server refuses it. The section never starts a review. */
import { act, fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test } from "vitest";
import { FakeSocket, screenPage } from "./fake-socket";
import { renderAppRoute } from "./render-route";
import COMPARE from "./fixtures/review-benchmark-compare.json";
import RUNS from "./fixtures/review-benchmark-runs.json";

type Reply = unknown | ((request: Record<string, unknown>) => unknown);

const REFUSED = {
  baseline: "20261226T080000Z-1111aaaa",
  variant: COMPARE.variant,
  state: "refused",
  reasons: [{ field: "corpus_version", baseline: "0.9.0", variant: "1.0.0" }],
  provisional: false,
  metrics: null,
  categories: null,
  macro_average: null,
  usage: null,
};

const answered = new WeakSet<object>();
/** Answers every waiting read of the section. */
function answer(socket: FakeSocket, replies: Record<string, Reply>) {
  for (const body of socket.sent.filter((sent) => String(sent.type) in replies && !answered.has(sent))) {
    answered.add(body);
    const reply = replies[String(body.type)];
    const value = typeof reply === "function" ? (reply as (request: unknown) => unknown)(body) : reply;
    act(() => socket.reply(screenPage(body.id, String(body.type), JSON.stringify(value))));
  }
}

function renderBenchmark(runs: unknown = RUNS, language = "") {
  const { socket } = renderAppRoute(`#/review-benchmark${language}`);
  answer(socket, { "review_benchmark.snapshot": runs });
  return socket;
}

const $ = (selector: string) => document.querySelector(selector) as HTMLElement;
const cells = (selector: string) => [...document.querySelectorAll(`${selector} td`)].map((cell) => cell.textContent?.replace(/\s/g, " "));
const openTab = (name: RegExp) => act(() => fireEvent.click(screen.getByRole("tab", { name })));

describe("the runs and their metrics", () => {
  beforeEach(() => {
    FakeSocket.reset();
    localStorage.clear();
  });

  test("the section stands in the menu under its own name, apart from FMEA and orchestration", () => {
    renderBenchmark();
    const link = screen.getByRole("link", { name: "Review benchmark" });
    expect(link.getAttribute("href")).toBe("#/review-benchmark");
    expect(link.getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Review benchmark");
  });

  test("shows the newest run: the median, the range, every repeat, the categories and the cost", () => {
    renderBenchmark();
    expect([...document.querySelectorAll("#benchmark-runs [data-run]")].map((row) => row.getAttribute("data-state"))).toEqual(["ok", "ok", "ok", "stale", "invalid"]);
    expect($("#benchmark-report").dataset.run).toBe(COMPARE.variant);
    expect(cells('#benchmark-metrics [data-metric="recall"]')).toEqual(["50 %", "50 %..50 %", "1/2", "1/2", "1/2"]);
    expect(cells('#benchmark-categories [data-category="boundary-condition"]')[0]).toContain("100 %");
    expect($('#benchmark-categories [data-category="macro_average"]').textContent).toContain("категорий: 2");
    expect($('[data-fact="duration_ms"]').textContent).toContain("18 с");
    expect($('[data-fact="sessions"]').textContent).toContain("12/12");
    expect($("#benchmark-pending")).toBeNull();
  });

  test("a metric without a denominator is «нет данных», never a zero", () => {
    renderBenchmark();
    expect(cells('#benchmark-categories [data-category="state-invariant"]')[1]).toBe("нет данных нет данных");
  });

  test("open disputes and incomplete sessions are named beside the metrics", () => {
    renderBenchmark();
    act(() => fireEvent.click($(`[data-run="${COMPARE.baseline}"]`)));
    expect($("#benchmark-pending").textContent).toContain("ждут 2 находок");
    act(() => fireEvent.click($('[data-run="20261226T080000Z-1111aaaa"]')));
    expect($("#benchmark-incomplete").textContent).toContain("1 из 12");
    expect($("#benchmark-incomplete").textContent).toContain("py-001 · faulty · 3: timeout");
  });

  test("a stale report names the command that repairs it, an unreadable run its reason", () => {
    renderBenchmark();
    act(() => fireEvent.click($('[data-run="20261225T080000Z-2222bbbb"]')));
    expect($("#benchmark-problem").textContent).toContain("report.json не следует из run.json");
    expect($("#benchmark-problem code").textContent).toBe(
      `python -m benchmarks.review_benchmark score --run-dir ${RUNS.directory}/20261225T080000Z-2222bbbb`,
    );
    expect($("#benchmark-metrics")).not.toBeNull();
    act(() => fireEvent.click($('[data-run="20261224T080000Z-3333cccc"]')));
    expect($("#benchmark-problem").textContent).toContain("adjudications: missing keys");
    expect($("#benchmark-metrics")).toBeNull();
  });

  test("a console without the package and a project without runs say so", () => {
    renderBenchmark({ state: "unavailable", reason: "package-missing", directory: "", hidden: 0, runs: [] });
    expect($("#benchmark-unavailable").textContent).toContain("нет пакета Review benchmark");
    expect(screen.queryByRole("tab")).toBeNull();
    document.body.innerHTML = "";
    renderBenchmark({ ...RUNS, runs: [] });
    expect($("#benchmark-empty").textContent).toContain(RUNS.directory);
  });

  test("speaks English", () => {
    renderBenchmark(RUNS, "?lang=en");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Review benchmark");
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toContain("1Runs and metrics5");
    expect(cells('#benchmark-metrics [data-metric="recall"]')[0]).toBe("50%");
    expect($("main#content").textContent).not.toMatch(/[а-яё]/i);
  });
});

describe("the comparison", () => {
  beforeEach(() => {
    FakeSocket.reset();
    localStorage.clear();
  });

  test("is asked only on its tab and compares the newest run with the newest older one of its corpus", () => {
    const socket = renderBenchmark();
    expect(socket.sent.some((sent) => sent.type === "review_benchmark.compare")).toBe(false);
    openTab(/Сравнение/);
    expect(socket.request("review_benchmark.compare")).toMatchObject({ baseline: COMPARE.baseline, variant: COMPARE.variant });
    expect(socket.request("review_benchmark.compare")).not.toHaveProperty("force");
    answer(socket, { "review_benchmark.compare": COMPARE });
    expect($("#benchmark-provisional")).not.toBeNull();
    const recall = cells('#benchmark-comparison [data-scope="all"][data-metric="recall"]');
    expect(recall[3]).toBe("+50 п.п.");
    expect(cells('#benchmark-comparison [data-scope="usage"][data-metric="tokens"]')[3]).toBe("0");
  });

  test("another corpus version is refused with its reason and without any metric", () => {
    const socket = renderBenchmark();
    openTab(/Сравнение/);
    answer(socket, { "review_benchmark.compare": COMPARE });
    act(() => fireEvent.change($("#benchmark-baseline"), { target: { value: REFUSED.baseline } }));
    expect(socket.request("review_benchmark.compare")).toMatchObject({ baseline: REFUSED.baseline, variant: REFUSED.variant });
    // The numbers of the earlier pair are gone before the answer comes.
    expect($("#benchmark-comparison")).toBeNull();
    answer(socket, { "review_benchmark.compare": REFUSED });
    expect($("#benchmark-refused").textContent).toContain("нельзя сравнивать");
    expect($('#benchmark-reasons [data-reason="corpus_version"]').textContent).toBe("Версия корпуса0.9.01.0.0");
    expect($("#benchmark-comparison")).toBeNull();
    expect($("#benchmark-compare").textContent).not.toMatch(/%|п\.п\./);
  });

  test("an unreadable run is not offered, and one readable run leaves nothing to compare", () => {
    renderBenchmark();
    openTab(/Сравнение/);
    expect($("#benchmark-variant").querySelectorAll("option")).toHaveLength(4);
    document.body.innerHTML = "";
    renderBenchmark({ ...RUNS, runs: [RUNS.runs[0], RUNS.runs[4]] });
    openTab(/Сравнение/);
    expect($("#benchmark-compare-empty")).not.toBeNull();
  });

  test("speaks English", () => {
    const socket = renderBenchmark(RUNS, "?lang=en");
    openTab(/Comparison/);
    answer(socket, { "review_benchmark.compare": REFUSED });
    expect($("main#content").textContent).not.toMatch(/[а-яё]/i);
  });
});
