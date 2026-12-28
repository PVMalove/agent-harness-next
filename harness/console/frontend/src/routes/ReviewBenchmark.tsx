/* «Review benchmark» (ADR 0055): the research track that compares review algorithms on a fixed
   corpus. The section stands apart from orchestration, Mutation QA and the Release Gate: it reads
   the runs below reports/review-benchmark/ and never starts a review.
   «Прогоны и метрики»: the runs and the report of the selected one. «Сравнение»: a variant against
   a baseline, refused by the server when the corpora differ. */
import { useEffect, useState } from "react";
import { PageHeader, PipeTabs, RefreshButton, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { CompareTab } from "../reviewBenchmark/CompareTab";
import type { Pair } from "../reviewBenchmark/CompareTab";
import { RunsTab } from "../reviewBenchmark/RunsTab";
import { defaultPair } from "../reviewBenchmark/model";
import { useScreen } from "../screens/useScreen";
import { TabPanel } from "../views/Tabs";
import { parseBenchmark } from "../ws/reviewBenchmark";

type Tab = "runs" | "compare";

export function ReviewBenchmark() {
  const { t, plural, section } = useI18n();
  const benchmark = useScreen({ type: "review_benchmark.snapshot" }, parseBenchmark);
  const data = benchmark.data;
  const [tab, setTab] = useState<Tab>("runs");
  const [selected, setSelected] = useState<string | null>(null);
  const [chosen, setChosen] = useState<Pair | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => setRound((value) => value + 1), [data]);

  const runs = data?.runs ?? [];
  const run = runs.find((item) => item.run_id === selected) ?? runs[0] ?? null;
  const known = (id: string) => runs.some((item) => item.run_id === id && item.state !== "invalid");
  const pair = chosen && known(chosen.baseline) && known(chosen.variant) ? chosen : defaultPair(runs);

  const tabs = [
    { id: "runs", label: t("Прогоны и метрики"), badge: data ? runs.length : undefined },
    { id: "compare", label: t("Сравнение") },
  ];
  return (
    <div className="ds-page ds-fit ds-rb-page" data-section="Review benchmark">
      <PageHeader
        title={section("Review benchmark")}
        subtitle={t("Сравнение алгоритмов ревью на фиксированном корпусе; на Release Gate и публикацию не влияет.")}
        actions={
          <>
            {data?.state === "ready" && (
              <span className="ds-head-note" id="benchmark-note" title={data.directory}>
                {plural(runs.length + data.hidden, ["прогон", "прогона", "прогонов"], ["run", "runs"])}
              </span>
            )}
            <RefreshButton id="benchmark-refresh" className="ds-btn" loading={benchmark.loading} onClick={() => benchmark.refresh(true)} disabled={benchmark.loading && data !== null}>
              {" "}{t("Перечитать прогоны")}
            </RefreshButton>
          </>
        }
      />
      <ScreenState screen={benchmark} noun="Прогоны Review benchmark недоступны" />
      {data?.state === "unavailable" && (
        <div className="ds-alert" id="benchmark-unavailable" role="status">
          <div>
            <b>{t("В этой установке нет пакета Review benchmark")}</b>
            <p>{t("Стенд работает только в репозитории харнесса: откройте консоль из него.")}</p>
          </div>
        </div>
      )}
      {data?.state === "ready" && !run && (
        <div className="ds-alert" id="benchmark-empty" role="status">
          <div>
            <b>{t("Прогонов ещё нет")}</b>
            <p>
              {t("Запустите сравнение в терминале; прогон появится в каталоге {directory}.", { directory: data.directory })}{" "}
              <code>python -m benchmarks.review_benchmark run --reviewer-config reviewer.json</code>
            </p>
          </div>
        </div>
      )}
      {data && run && (
        <>
          <div className="ds-tabs-bar">
            <PipeTabs id="benchmark" label={t("Разделы Review benchmark")} tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
          </div>
          <TabPanel id="benchmark" tab="runs" value={tab} className="ds-tabpanel">
            <RunsTab snapshot={data} selected={run} onSelect={setSelected} />
          </TabPanel>
          <TabPanel id="benchmark" tab="compare" value={tab} className="ds-tabpanel">
            <CompareTab runs={runs} pair={pair} round={round} onPair={setChosen} />
          </TabPanel>
        </>
      )}
    </div>
  );
}
