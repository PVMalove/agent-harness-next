/* The Repo Map banner of «Файлы и символы» (R11): the «Общий / По задаче» switch, the task picker
   and a mini dashboard of five tiles. «Общий» reads the general map of HEAD (built without seeds),
   «По задаче» the map the newest Context Package of the chosen batch recorded. No file is listed
   here: the left panel lists them. */
import type { ReactNode } from "react";
import { Loading } from "../ds";
import { useI18n } from "../i18n";
import type { ContextMap } from "../ws/contextMap";
import type { BatchSummary } from "../ws/ledger";
import type { RepoMap, RepoMapFacts } from "../ws/repoMap";
import type { TaskMapState } from "../routes/useRepoMap";
import { KIND_SHORT, SEED_SOURCES, ago, countBy, fileName, hubs, outsideCount, share, stepCounts, taskFiles } from "./model";
import type { Tone } from "./model";

export type MapMode = "general" | "task";

function Tile({ k, right, children, id }: { k: string; right?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <div className="ds-rm-tile" id={id}>
      <div className="ds-rm-tile-k"><span>{k}</span>{right !== undefined && <span>{right}</span>}</div>
      {children}
    </div>
  );
}

function Bar({ parts, label }: { parts: readonly [number, Tone, string?][]; label?: string }) {
  return (
    <div className="ds-rm-bar" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {parts.filter(([width]) => width > 0).map(([width, tone, title], i) => (
        <i key={i} className={`ds-rm-bar-${tone}`} style={{ width: `${width}%` }} title={title} />
      ))}
    </div>
  );
}

const thousands = (value: number) => (value % 1000 === 0 ? `${value / 1000}k` : String(value));

/** Map and RAG tokens against their budgets and the share of the Context Package ceiling. A task
    map also measures its symbol graph (`graph`) against the package budget; `ceiling` is the
    content counted against the ceiling and the ceiling itself. */
function Tokens({ map, mapMax, rag, ragMax, graph, ceiling }: {
  map: number | null; mapMax: number | null; rag: number | null; ragMax: number | null;
  graph?: [used: number, max: number | null]; ceiling: [used: number, max: number | null];
}) {
  const { t, language } = useI18n();
  const number = (n: number) => n.toLocaleString(language === "en" ? "en" : "ru");
  const [content, max] = ceiling;
  return (
    <Tile k={t("Токены")} right={max === null ? undefined : `≤ ${number(max)}`} id="repo-tile-tokens">
      <div className="ds-rm-pair"><span>Map</span><Bar parts={[[share(map ?? 0, mapMax ?? map ?? 0), "ok"]]} /><b>{map === null ? "—" : number(map)}/{mapMax === null ? "—" : thousands(mapMax)}</b></div>
      {graph ? (
        <div className="ds-rm-pair"><span>symbol_graph</span><Bar parts={[[share(graph[0], graph[1] ?? graph[0]), "ok"]]} /><b>{number(graph[0])}/{graph[1] === null ? "—" : thousands(graph[1])}</b></div>
      ) : null}
      <div className="ds-rm-pair"><span>RAG</span><Bar parts={[[share(rag ?? 0, ragMax ?? 0), "warn"]]} />
        <b title={rag === null ? t("Общая карта строится без отбора памяти") : undefined}>{rag === null ? "—" : number(rag)}/{ragMax === null ? "—" : thousands(ragMax)}</b></div>
      <div className="ds-rm-tile-s">{max === null ? t("потолок Context Package не задан") : t("{share}% потолка Context Package", { share: Math.round((content / max) * 100) })}</div>
    </Tile>
  );
}

function GeneralTiles({ facts, map }: { facts: RepoMapFacts; map: RepoMap }) {
  const { t, language } = useI18n();
  const general = facts.general;
  const built = ago(general?.built_at);
  const top = hubs(map)[0];
  const kinds = countBy(map.edges, (e) => e.kind);
  const levels = countBy(map.edges, (e) => e.confidence);
  const allowed = general?.policy_allowed ?? null;
  const python = facts.language_files.python;
  const mapMax = typeof map.parser_provenance.max_tokens === "number" ? map.parser_provenance.max_tokens : null;
  return (
    <>
      <Tile k={t("Снимок")} right={map.tier} id="repo-tile-snapshot">
        <div className="ds-rm-tile-v">HEAD <small>{map.commit.slice(0, 8)}</small></div>
        <div className="ds-rm-tile-s">{built ? `${t("построена {ago}", { ago: t(built.text, built.values) })} · ` : ""}{t("без seeds")}</div>
      </Tile>
      <Tile k={t("Файлы в карте")} right={python === undefined ? undefined : `.py ${python.toLocaleString(language === "en" ? "en" : "ru")}`} id="repo-tile-files">
        <div className="ds-rm-tile-v">{map.files.length} <small>{allowed === null ? t("файлов") : t("из {count} разрешённых", { count: allowed })}</small></div>
        <Bar parts={[[allowed ? share(map.files.length, allowed) : 0, "ok"]]} />
      </Tile>
      <Tile k={t("Связи")} right={map.edges.length} id="repo-tile-edges">
        <div className="ds-rm-tile-v">{kinds.length ? kinds.map(([kind, n]) => <span key={kind}>{n} <small>{KIND_SHORT[kind as keyof typeof KIND_SHORT] ?? kind}</small> </span>) : <small>{t("связей нет")}</small>}</div>
        <div className="ds-rm-tile-s">{levels.map(([level, n]) => `${level} ${n}`).join(" · ")}</div>
      </Tile>
      <Tile k={t("Главный хаб")} right={t("входящих")} id="repo-tile-hub">
        {top && top.incoming > 0 ? <>
          <div className="ds-rm-tile-v ds-rm-mono" title={top.path}>{fileName(top.path)}</div>
          <div className="ds-rm-tile-s" title={top.path}>{t("входящих {count}", { count: top.incoming })} · {top.path}</div>
        </> : <div className="ds-rm-tile-s">{t("связей нет")}</div>}
      </Tile>
      <Tokens map={map.estimated_tokens} mapMax={mapMax} rag={null} ragMax={facts.memory.max_tokens}
        ceiling={[map.estimated_tokens, mapMax !== null && facts.memory.max_tokens !== null ? mapMax + facts.memory.max_tokens : null]} />
    </>
  );
}

function TaskTiles({ task, general }: { task: ContextMap; general: RepoMap | null }) {
  const { t, language } = useI18n();
  const number = (n: number) => n.toLocaleString(language === "en" ? "en" : "ru");
  const seeds = SEED_SOURCES.map(([source, short, tone]) => ({ source, short, tone, n: task.seeds[source] ?? 0 })).filter((s) => s.n > 0);
  const seedTotal = seeds.reduce((n, s) => n + s.n, 0);
  const inside = taskFiles(task);
  const outside = outsideCount(task);
  const steps = stepCounts(task);
  const deepest = steps.length ? Math.max(...steps.map(([step]) => step)) : 0;
  const compare = task.general;
  const dTok = compare ? task.budgets.map_tokens - compare.tokens : null;
  const dFiles = compare ? inside - compare.files : null;
  const signed = (n: number) => `${n > 0 ? "+" : n < 0 ? "−" : "±"}${number(Math.abs(n))}`;
  const levels = (["high", "medium"] as const).filter((level) => task.edge_confidence[level] > 0);
  return (
    <>
      <Tile k={t("Seeds")} right={t("{count} источн.", { count: seeds.length })} id="repo-tile-seeds">
        <div className="ds-rm-tile-v">{seedTotal} <small>{t("seeds задачи")}</small></div>
        <Bar parts={seeds.map((s) => [share(s.n, seedTotal), s.tone, `${t(s.short)}: ${s.n}`] as [number, Tone, string])} />
        <div className="ds-rm-tile-s">{seeds.length ? seeds.map((s, i) => <span key={s.source}>{i ? " · " : ""}<i className={`ds-dot ds-dot-${s.tone}`} aria-hidden="true" /> {t(s.short)} {s.n}</span>) : t("seeds не записаны")}</div>
      </Tile>
      <Tile k={t("Охват")} right={t("{count} проверено", { count: inside + outside })} id="repo-tile-scope">
        <div className="ds-rm-tile-v">{inside} <small>{t("в карте · {count} вне", { count: outside })}</small></div>
        <Bar parts={[[share(inside, inside + outside), "ok"], [share(outside, inside + outside), "idle"]]} />
      </Tile>
      <Tile k={t("Глубина графа")} right={task.budgets.symbol_graph_depth === null ? "BFS" : `BFS ≤ ${task.budgets.symbol_graph_depth}`} id="repo-tile-depth">
        <div className="ds-rm-tile-v">{deepest} <small>{t(deepest === 1 ? "шаг от seeds" : "шага от seeds")}</small></div>
        <Bar parts={steps.map(([step, n]) => [share(n, inside), step === 0 ? "ok" : step === 1 ? "warn" : "idle", `${t("шаг {step}", { step })}: ${n}`] as [number, Tone, string])} />
        <div className="ds-rm-tile-s">{steps.map(([step, n]) => `${t("шаг {step}", { step })}: ${n}`).join(" · ")}{levels.length ? ` · ${levels.join(" / ")}` : ""}</div>
      </Tile>
      <Tile k={t("Против общей")} right={compare ? `${t("{count} ф.", { count: compare.files })} · ${number(compare.tokens)} tok` : undefined} id="repo-tile-compare">
        {compare && dTok !== null && dFiles !== null ? <>
          <div className="ds-rm-tile-v">{signed(dTok)} <small>tok · {signed(dFiles)} {t("файл.")}</small></div>
          <div className={`ds-rm-tile-s ds-rm-${dTok <= 0 && dFiles <= 0 ? "ok" : "warn"}`}
            title={t("общих {both} · только в задаче {task} · только в общей {general}", { both: compare.both, task: compare.task_only, general: compare.general_only })}>
            {t(dTok <= 0 && dFiles <= 0 ? "карта уже и дешевле общей" : "карта шире общей")}</div>
        </> : <div className="ds-rm-tile-s">{t(general ? "общей карты для коммита пакета нет" : "общей карты нет")}</div>}
      </Tile>
      <Tokens map={task.budgets.repo_map_tokens} mapMax={task.budgets.repo_map_max_tokens} rag={task.budgets.memory_tokens} ragMax={task.budgets.memory_max_tokens}
        graph={[task.budgets.map_tokens, task.budgets.package_max_tokens]}
        ceiling={[task.budgets.map_tokens + task.budgets.memory_tokens, task.budgets.package_max_tokens]} />
    </>
  );
}

const TASK_ERRORS: Readonly<Record<string, string>> = {
  not_found: "У batch нет Context Package с картой",
  invalid: "Сервер вернул некорректную карту задачи",
};

export function Banner({ mode, onMode, batches, batch, onBatch, facts, map, task }: {
  mode: MapMode;
  onMode: (mode: MapMode) => void;
  batches: BatchSummary[] | null;
  batch: string | null;
  onBatch: (batch: string) => void;
  facts: RepoMapFacts;
  map: RepoMap | null;
  task: TaskMapState;
}) {
  const { t, state: word } = useI18n();
  const commit = task.data ? (task.data.candidate_commit ?? task.data.base_commit) : null;
  let body: ReactNode;
  if (mode === "general") body = map ? <GeneralTiles facts={facts} map={map} /> : <p className="ds-rm-note">{t(facts.head ? "Кэша карты для HEAD нет" : "HEAD не найден")}</p>;
  else if (batches !== null && batches.length === 0) body = <p className="ds-rm-note">{t("В ledger нет batch: карте задачи не из чего строиться")}</p>;
  else if (task.data) body = <TaskTiles task={task.data} general={map} />;
  else if (task.error) body = <p className="ds-rm-note" role="alert" data-code={task.error.code}>{t(TASK_ERRORS[task.error.code] ?? "Не удалось прочитать карту задачи")}</p>;
  else body = <Loading label={t("Читаю карту задачи…")} />;
  return (
    <section className="ds-panel ds-rm-island ds-rm-banner" id="repo-banner" aria-label="Repo Map">
      <div className="ds-rm-head">
        <div className="ds-rm-head-l">
          <h2 className="ds-rm-h">Repo Map</h2>
          <div className="ds-rm-seg ds-rm-seg-strong" role="group" aria-label={t("Режим карты")} id="repo-mode">
            <button type="button" aria-pressed={mode === "general"} onClick={() => onMode("general")}>{t("Общий")}</button>
            <button type="button" aria-pressed={mode === "task"} onClick={() => onMode("task")}>{t("По задаче")}</button>
          </div>
          {mode === "task" && batches && batches.length > 0 && (
            <select className="ds-rm-task-sel" id="repo-task" aria-label={t("Задача для Repo Map")} value={batch ?? ""} onChange={(e) => onBatch(e.target.value)}>
              {batches.map((b) => <option key={b.batch_id} value={b.batch_id}>{[b.ticket, b.title, b.batch_id, word(b.state)].filter(Boolean).join(" · ")}</option>)}
            </select>
          )}
        </div>
        <span className="ds-rm-faint ds-rm-mono">{mode === "task"
          ? `${t("seeds задачи → BFS по графу")}${commit ? ` · commit ${commit.slice(0, 8)}` : ""}`
          : t("обзор репозитория · ранжирование по входящим связям")}</span>
      </div>
      <div className="ds-rm-dash" id="repo-dash" data-mode={mode}>{body}</div>
    </section>
  );
}
