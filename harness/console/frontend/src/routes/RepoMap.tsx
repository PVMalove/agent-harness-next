/* Repo Map and RAG memory, design v4 R11 (docs/rfc/web-console-v4.md §3): three pill tabs.
   «Файлы и символы»: the Repo Map banner with the «Общий / По задаче» switch and five tiles, the
   file list (task map by graph steps or hubs, tree, symbols) and the selected file's signatures and
   relations. «RAG-память»: the ADR 0010 loop, the memory policy and the index pointers.
   «Граф связей и хабы»: the three-zone graph, the edge table, hubs, diagnostics and provenance.
   «Общий» is the general map of HEAD (repo_map.snapshot, built without seeds); «По задаче» the map
   the newest Context Package of the chosen batch recorded (context_package.map). Opening the page
   never builds anything: «Перестроить HEAD» runs the catalog command of the job section
   `repo-map` through the CommandPanel, which asks for confirmation first. */
import { useMemo, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { downloadJson } from "../diagnostics/exportReport";
import { Loading, PageHeader, PipeTabs, RefreshButton } from "../ds";
import { useI18n } from "../i18n";
import { Icon } from "../icons";
import { Banner } from "../repomap/Banner";
import type { MapMode } from "../repomap/Banner";
import { GraphTab } from "../repomap/GraphTab";
import { MemoryTab, memoryState } from "../repomap/MemoryTab";
import { agoSeconds, hubs, taskFiles, taskGroups } from "../repomap/model";
import { TabPanel } from "../views/Tabs";
import { FilesTab } from "./repoMapViews";
import type { LeftMode } from "./repoMapViews";
import { useBatches, useContextMap, useRepoMap } from "./useRepoMap";

type Tab = "files" | "memory" | "graph";

const ERROR_LABELS: Readonly<Record<string, string>> = {
  invalid: "Сервер вернул некорректный снимок Repo Map",
  invalid_build: "Результат построения не соответствует схеме Repo Map",
  truncated: "Вывод Repo Map CLI обрезан: карта слишком велика",
  build_failed: "Не удалось построить Repo Map",
  snapshot_expired: "Снимок Repo Map устарел: обновите страницу",
};
const BUILD_REASON =
  "Построение карты запускает Repo Map CLI для HEAD с --no-cache: существующий кэш для HEAD обходится и перезаписывается. В режиме tier=full CLI может установить offline parser bundle (uv pip install --offline) в .harness/.sandboxes/cache/repo_map/parser_bundle/; сеть не используется.";

export function RepoMap() {
  const { t, language, section } = useI18n();
  const { state, facts, ageSeconds, map: current, loading: repoLoading, error, refresh: refreshRepoMap, onBuilt } = useRepoMap();
  const { batches } = useBatches();
  const [tab, setTab] = useState<Tab>("files");
  const [mode, setMode] = useState<MapMode>("general");
  const [chosen, setChosen] = useState<string | null>(null);
  const [leftMode, setLeftMode] = useState<LeftMode>("map");
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const [request, setRequest] = useState<RunRequest | null>(null);

  // HEAD has no cached map: the latest cached map of another commit is shown, marked stale.
  const stale = current ? null : (facts?.stale_map ?? null);
  const map = current ?? stale;
  const batch = chosen ?? batches?.[0]?.batch_id ?? null;
  const task = useContextMap(mode === "task" ? batch : null);
  const groups = useMemo(() => (mode === "task" && task.data ? taskGroups(task.data) : null), [mode, task.data]);
  const listed = mode === "task" ? (groups?.flatMap((g) => g.rows.map((r) => r.path)) ?? []) : map ? hubs(map).map((h) => h.path) : [];
  const known = (path: string) => listed.includes(path) || (map?.files.some((f) => f.path === path) ?? false);
  const selected = picked !== null && known(picked) ? picked : (listed[0] ?? map?.files[0]?.path ?? null);

  const switchMode = (next: MapMode) => {
    setMode(next);
    setLeftMode("map");
    setPicked(null);
  };
  const select = (path: string) => setPicked(path);
  const online = state.status === "connected";
  const rebuild = (primary: boolean, label = "Перестроить HEAD") => (
    <button className={primary ? "ds-btn ds-btn-primary" : "ds-btn"} type="button" disabled={!facts?.head || !online}
      onClick={() => { if (facts?.head) setRequest({ command_id: "repo-map-build", values: { commit: facts.head }, nonce: Date.now(), reason: t(BUILD_REASON) }); }}>
      {t(label)}
    </button>
  );
  const exportMap = () => {
    if (mode === "task" && task.data) downloadJson(`context-map-${task.data.batch_id ?? batch ?? "batch"}.json`, task.data);
    else if (map) downloadJson(`repo-map-${map.commit.slice(0, 12)}.json`, map);
  };
  const refresh = () => {
    refreshRepoMap();
    if (mode === "task" && batch) task.refresh();
  };

  const memory = facts ? memoryState(facts.memory) : null;
  const corpus = facts ? Object.entries(facts.memory.by_source).map(([kind, n]) => `${n} ${kind}`).join(" · ") : "";
  const ticket = batches?.find((b) => b.batch_id === batch)?.ticket || batch;
  const tabs = [
    {
      id: "files",
      label: t("Файлы и символы"),
      badge: mode === "task"
        ? task.data ? <><i className="ds-dot ds-dot-ok" />{ticket} · {taskFiles(task.data)}</> : undefined
        : map ? <><i className="ds-dot ds-dot-warn" />{t("хабы")}</> : undefined,
    },
    {
      id: "memory",
      label: t("RAG-память"),
      badge: memory ? <><i className={`ds-dot ds-dot-${memory.tone}`} />{corpus || t(facts?.memory.enabled ? "нет индекса" : "выкл")}</> : undefined,
    },
    { id: "graph", label: t("Граф связей и хабы"), badge: map ? map.edges.length : undefined },
  ];
  const general = facts?.general ?? null;
  const tracked = general && general.policy_allowed !== null && general.policy_excluded !== null ? general.policy_allowed + general.policy_excluded : null;
  const python = facts?.language_files.python;
  const tier = map?.tier ?? facts?.tier.tier ?? null;
  const age = ageSeconds === null ? null : agoSeconds(ageSeconds);

  return (
    <div className="ds-page ds-fit ds-rm-page" data-section="Repo Map">
      <PageHeader
        // The heading is the menu item (tests/web/shell.test.tsx); the mockup's «Repo Map и RAG-память»
        // needs the menu item renamed in navigation.ts first.
        title={section("Repo Map")}
        subtitle={t("Карта кода под задачу: seeds из тикета и batch, граф импортов и память проекта (FTS5 / ADR 0010) для Context Package.")}
        actions={<>
          {age && <span className="ds-head-note ds-rm-mono" id="repo-updated" title={`${t("Кэш")} · ${ageSeconds ?? 0} s`}>{t("Снимок")} {t(age.text, age.values)}</span>}
          <RefreshButton className="ds-btn" id="repo-refresh" loading={repoLoading || (mode === "task" && task.loading)} onClick={refresh} disabled={!online}>{" "}{t("Обновить")}</RefreshButton>
          {rebuild(true)}
          <button className="ds-btn" type="button" disabled={mode === "task" ? !task.data : !map} onClick={exportMap}><Icon name="download" className="ds-ic-sm" /> {t("Экспорт")}</button>
        </>}
      />
      {error && <p role="alert" className="ds-alert ds-alert-err" data-code={error}>{t(ERROR_LABELS[error] ?? "Не удалось прочитать Repo Map")}</p>}
      {!facts ? (error ? null : <Loading label={t("Читаю снимок Repo Map…")} />) : <>
        <div className="ds-tabs-bar" id="repo-tabs-bar">
          <PipeTabs id="repo" label="Repo Map" tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
          <span className="ds-rm-tabs-meta">
            {tracked !== null && <span className="ds-rm-pill" id="repo-tracked">{t("{count} файлов", { count: tracked.toLocaleString(language === "en" ? "en" : "ru") })}{python === undefined ? "" : ` · ${python.toLocaleString(language === "en" ? "en" : "ru")} .py`}</span>}
            {tier && <span className={`ds-rm-pill ds-rm-${tier === "full" ? "ok" : "err"}`} id="repo-tier" title={map?.degradation_reason || facts.tier.reason || undefined}>
              <i className={`ds-dot ds-dot-${tier === "full" ? "ok" : "err"}`} aria-hidden="true" />tier: {tier}{map && map.tier !== facts.tier.tier ? ` (${t("политика")}: ${facts.tier.tier})` : ""}</span>}
          </span>
        </div>
        {stale && <div className="ds-rm-alert ds-rm-alert-warn" id="repo-stale" role="status">
          <span><b>{t("Карта устарела для HEAD")}</b> · {t("Для HEAD {head} карты в кэше нет; показана последняя карта коммита {commit}.", { head: facts.head?.slice(0, 12) ?? "—", commit: stale.commit.slice(0, 12) })}</span>
          {rebuild(false, "Перестроить")}
        </div>}
        <TabPanel id="repo" tab="files" value={tab} className="ds-tabpanel ds-rm-tab">
          <Banner mode={mode} onMode={switchMode} batches={batches} batch={batch} onBatch={(next) => { setChosen(next); setPicked(null); }} facts={facts} map={map} task={task} />
          <FilesTab map={map} facts={facts} taskMode={mode === "task"} groups={groups} leftMode={leftMode} onLeftMode={setLeftMode}
            selected={selected} onSelect={select} onGraph={(path) => { setPicked(path); setTab("graph"); }} query={query} onQuery={setQuery} />
        </TabPanel>
        <TabPanel id="repo" tab="memory" value={tab} className="ds-tabpanel ds-rm-tab">
          <MemoryTab facts={facts} task={mode === "task" ? task.data : null} />
        </TabPanel>
        <TabPanel id="repo" tab="graph" value={tab} className="ds-tabpanel ds-rm-tab">
          <GraphTab facts={facts} map={map} selected={selected} onSelect={select} onOpen={(path) => { setPicked(path); setTab("files"); }} />
        </TabPanel>
      </>}
      <div className="ds-legacy-island ds-rm-jobs">
        {/* A new HEAD remounts the panel: a confirmation opened for the old HEAD is dropped. */}
        <CommandPanel key={facts?.head ?? "none"} section="repo-map" confirmAll listed={false} request={request} onJobDone={onBuilt} />
      </div>
    </div>
  );
}
