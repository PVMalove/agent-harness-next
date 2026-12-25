/* «Файлы и символы» of Repo Map (R11): the left island lists the files (the task map by graph
   steps, or the hubs of the general map; the IDE tree; the symbols) over the coverage and parser
   footer, the right island shows the selected file: its coloured AST signatures and its compact
   outgoing and incoming relations. Signatures and relations come from the general map of HEAD;
   a task file it lacks says so. Nothing here runs a command. */
import { useState } from "react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { FileGlyph } from "../repomap/FileGlyph";
import { derivedFor, dirOf, fileName, highlight, hubs, isDocument, KIND_SHORT, languageOf, parserTone, relations, taskPlace } from "../repomap/model";
import type { TaskGroup } from "../repomap/model";
import { PARSER_WORDS } from "../ws/repoMap";
import type { MapEdge, RepoMap, RepoMapFacts } from "../ws/repoMap";

export type LeftMode = "map" | "tree" | "symbols";

/** A file's parser status in words of `language`; an unknown status as recorded, none as «—». */
export function parserWord(status: string | undefined, language: string): string {
  if (status === undefined) return "—";
  const words = PARSER_WORDS[status];
  return words ? words[language === "en" ? 1 : 0] : status;
}

function Row({ path, active, cut, no, status, statusTone, utilityScore, onSelect, label }: {
  path: string; active: boolean; cut?: boolean; no?: ReactNode; status: ReactNode; statusTone?: string;
  utilityScore?: number | null; onSelect: (path: string) => void; label?: string;
}) {
  return (
    <button type="button" className={`ds-rm-row${cut ? " ds-rm-cut" : ""}`} aria-pressed={active} title={path} data-path={path} onClick={() => onSelect(path)}>
      {no !== undefined && <span className="ds-rm-no" aria-hidden="true">{no}</span>}
      <FileGlyph doc={isDocument(path)} />
      <span className="ds-sr">{path}</span>
      <span className="ds-rm-name" aria-hidden="true">{label ?? fileName(path)}</span>
      {utilityScore != null && (
        <span className="ds-rm-pill ds-rm-pill-xs" data-utility-score={utilityScore}>{utilityScore}/10</span>
      )}
      <span className={`ds-rm-st${statusTone ? ` ds-rm-${statusTone}` : ""}`} aria-hidden="true">{status}</span>
    </button>
  );
}

function TaskList({ groups, selected, onSelect }: { groups: TaskGroup[]; selected: string | null; onSelect: (path: string) => void }) {
  const { t } = useI18n();
  return (
    <>{groups.map((group) => (
      <div key={group.key} role="group" aria-label={t(group.label.text, group.label.values)} data-group={group.key}>
        <div className="ds-rm-grp"><span>{t(group.label.text, group.label.values)}</span><span>{group.rows.length}</span></div>
        {group.rows.map((row) => (
          <Row key={row.path} path={row.path} active={row.path === selected} cut={row.cut} no={row.no ?? "—"}
            utilityScore={row.utilityScore} status={t(row.why.text, row.why.values)} onSelect={onSelect} />
        ))}
      </div>
    ))}</>
  );
}

function Tree({ map, query, selected, onSelect }: { map: RepoMap; query: string; selected: string | null; onSelect: (path: string) => void }) {
  const { t, language } = useI18n();
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  const shown = map.files.filter((f) => !query || f.path.toLowerCase().includes(query) || (f.signatures ?? []).some((s) => s.toLowerCase().includes(query)));
  const dirs = [...new Set(shown.map((f) => dirOf(f.path)))].filter((d) => d !== "./").sort();
  const toggle = (dir: string) => {
    const next = new Set(folded);
    if (next.has(dir)) next.delete(dir); else next.add(dir);
    setFolded(next);
  };
  const file = (path: string, nested: boolean) => {
    const status = map.files.find((f) => f.path === path)?.parser_status;
    const tone = parserTone(status);
    return (
      <button key={path} type="button" className="ds-rm-row" aria-pressed={path === selected} title={path} data-path={path} onClick={() => onSelect(path)}>
        {nested && <span className="ds-rm-guide" aria-hidden="true" />}
        <FileGlyph doc={isDocument(path)} />
        <span className="ds-sr">{path}</span>
        <span className="ds-rm-name" aria-hidden="true">{fileName(path)}</span>
        <span className={`ds-rm-st ds-rm-${tone === "ok" ? "muted" : tone}`} aria-hidden="true">{tone === "err" && <i className="ds-dot ds-dot-err" />}{parserWord(status, language)}</span>
      </button>
    );
  };
  if (!shown.length) return <p className="ds-rm-note">{t("Файлов нет")}</p>;
  return (
    <>
      {dirs.map((dir) => {
        const open = !folded.has(dir);
        const files = shown.filter((f) => dirOf(f.path) === dir);
        return (
          <div key={dir} role="group" aria-label={dir}>
            <button type="button" className="ds-rm-row ds-rm-dir" aria-expanded={open} onClick={() => toggle(dir)}>
              <svg className="ds-rm-chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
              <svg className="ds-rm-glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" /></svg>
              <span className="ds-rm-name">{dir}</span>
              <span className="ds-rm-st" aria-hidden="true">{files.length}</span>
            </button>
            {open && files.map((f) => file(f.path, true))}
          </div>
        );
      })}
      {shown.filter((f) => dirOf(f.path) === "./").map((f) => file(f.path, false))}
    </>
  );
}

function Symbols({ map, kinds, query, selected, onSelect }: {
  map: RepoMap; kinds: RepoMapFacts["symbol_kinds"]; query: string; selected: string | null; onSelect: (path: string) => void;
}) {
  const { t } = useI18n();
  const symbols = map.files.flatMap((f) => (f.signatures ?? []).map((name, i) => ({ name, path: f.path, kind: kinds?.[f.path]?.[i] ?? null, id: `${f.path}:${i}` })))
    .filter((s) => !query || s.name.toLowerCase().includes(query) || s.path.toLowerCase().includes(query));
  if (!symbols.length) return <p className="ds-rm-note">{t("Символов нет")}</p>;
  return (
    <>{symbols.map((s) => (
      <button key={s.id} type="button" className="ds-rm-row ds-rm-symbol" aria-pressed={s.path === selected} title={s.path} onClick={() => onSelect(s.path)}>
        <FileGlyph doc={false} />
        <span className="ds-rm-name">{s.name.trim()}</span>
        <span className="ds-rm-st">{s.kind ?? t("вид не записан")} · {fileName(s.path)}</span>
      </button>
    ))}</>
  );
}

/** The coverage of the map by file class and the parser languages under the left list. */
function Coverage({ facts, map }: { facts: RepoMapFacts; map: RepoMap | null }) {
  const { t } = useI18n();
  const c = derivedFor(facts, map) ? facts.coverage : null;
  // Counted on the stale map: its commit is named, never passed off as HEAD's.
  const other = c && map && map.commit !== facts.head ? t("карта {commit}", { commit: map.commit.slice(0, 12) }) : "";
  const grammars: unknown = map?.parser_provenance.grammars;
  const grammar: unknown = Array.isArray(grammars) ? grammars[0] : null;
  const abi = grammar && typeof grammar === "object" && "abi" in grammar ? String((grammar as { abi: unknown }).abi) : null;
  const languages = Object.entries(facts.language_files).map(([name, n]) => `${name} ${n}`).join(" · ");
  const cells: [string, number | null | undefined][] = [["Код", c?.source], ["Docs", c?.docs], ["Тесты", c?.tests], ["Искл.", c?.excluded]];
  return (
    <div className="ds-rm-cov" id="repo-coverage">
      <div className="ds-rm-cov-head">
        <span className="ds-rm-label">{t("Покрытие и парсер")}</span>
        <span className="ds-rm-faint ds-rm-mono">{[other, languages, abi ? `ABI ${abi}` : ""].filter(Boolean).join(" · ") || "—"}</span>
      </div>
      <div className="ds-rm-cov-grid">
        {cells.map(([label, value]) => (
          <div className="ds-rm-cov-cell" key={label}><span>{t(label)}</span><b>{value ?? "—"}</b></div>
        ))}
      </div>
    </div>
  );
}

function RelationList({ edges, side, onSelect }: { edges: MapEdge[]; side: "source" | "target"; onSelect: (path: string) => void }) {
  const { t } = useI18n();
  if (!edges.length) return <p className="ds-rm-none">{t("связей нет")}</p>;
  return (
    <div className="ds-rm-rel-list">
      {edges.map((edge, i) => {
        const path = edge[side];
        const tone = edge.confidence === "high" ? "ok" : edge.confidence === "medium" ? "warn" : "idle";
        return (
          <button type="button" className="ds-rm-rel" key={i} title={path} onClick={() => onSelect(path)}>
            <span className="ds-rm-rel-l"><i className={`ds-dot ds-dot-${tone}`} aria-hidden="true" /><b>{path}</b><span>{KIND_SHORT[edge.kind as keyof typeof KIND_SHORT] ?? edge.kind}</span></span>
            <span className={`ds-rm-pill ds-rm-pill-xs ds-rm-${tone}`}>{edge.confidence}</span>
          </button>
        );
      })}
    </div>
  );
}

function FileDetail({ map, facts, path, groups, taskMode, onSelect, onGraph }: {
  map: RepoMap | null; facts: RepoMapFacts; path: string | null; groups: TaskGroup[] | null; taskMode: boolean;
  onSelect: (path: string) => void; onGraph: (path: string) => void;
}) {
  const { t, language } = useI18n();
  if (!path) return <section className="ds-panel ds-rm-island ds-rm-detail" id="repo-file"><p className="ds-rm-note">{t("Файлов нет")}</p></section>;
  const file = map?.files.find((f) => f.path === path) ?? null;
  const tone = parserTone(file?.parser_status);
  const place = taskMode && groups ? taskPlace(groups, path) : null;
  const kinds = derivedFor(facts, map) && file ? facts.symbol_kinds?.[file.path] ?? null : null;
  const signatures = file?.signatures ?? [];
  const provenance = map?.parser_provenance ?? {};
  const engine = [typeof provenance.core_version === "string" ? `tree-sitter ${provenance.core_version}` : null,
    typeof provenance.bundle_source === "string" ? provenance.bundle_source : map?.parser ?? null].filter(Boolean).join(" · ");
  const rel = map && file ? relations(map, path) : { out: [], in: [] };
  const language_ = languageOf(path);
  return (
    <section className="ds-panel ds-rm-island ds-rm-detail" id="repo-file" aria-label={path}>
      <div className="ds-rm-head">
        <div className="ds-rm-head-l">
          <h2 className="ds-rm-h ds-rm-mono ds-rm-path" title={path}>{path}</h2>
          {file && <span className={`ds-rm-pill ds-rm-${tone}`}><i className={`ds-dot ds-dot-${tone}`} aria-hidden="true" />{parserWord(file.parser_status, language)}</span>}
          {language_ && <span className="ds-rm-pill">{language_}</span>}
          {taskMode && groups && (
            <span className={`ds-rm-pill${place && !place.cut ? " ds-rm-ok" : ""}`} id="repo-place">
              <i className={`ds-dot ds-dot-${place && !place.cut ? "ok" : "idle"}`} aria-hidden="true" />
              {place && !place.cut ? t("в карте задачи · шаг {step} · {why}", { step: place.step ?? 0, why: t(place.why.text, place.why.values) })
                : place ? t("вне карты · {why}", { why: t(place.why.text, place.why.values) }) : t("вне карты")}
              {place?.utilityScore != null && (
                <>
                  {" · "}
                  <span data-utility-score={place.utilityScore}>{place.utilityScore}/10</span>
                </>
              )}
            </span>
          )}
        </div>
        <button type="button" className="ds-btn ds-btn-sm" disabled={!file} onClick={() => onGraph(path)}>{t("В графе связей →")}</button>
      </div>
      <div className="ds-rm-code" id="repo-signatures">
        <div className="ds-rm-code-bar">
          <span className="ds-rm-code-title"><span className="ds-rm-label">{t("AST-сигнатуры")}</span><span className="ds-rm-faint ds-rm-mono">{signatures.length}</span></span>
          <span className="ds-rm-faint ds-rm-mono">{engine}</span>
        </div>
        <div className="ds-rm-code-body" data-scroll="text" role="region" tabIndex={0} aria-label={t("AST-сигнатуры")}>
          {!file ? <p className="ds-rm-note">{t(map ? "Файла нет в общей карте HEAD: сигнатуры и связи читаются только из неё" : "Кэша карты для HEAD нет")}</p>
            : tone === "err" ? <div className="ds-rm-ce ds-rm-ce-err"><span className="ds-rm-ce-n" aria-hidden="true">!</span><code>{file.parser_status}</code><span className="ds-rm-ce-kind ds-rm-err">{t("AST не построен")}</span></div>
            : signatures.length ? signatures.map((signature, i) => (
              <div className="ds-rm-ce" key={i}>
                <span className="ds-rm-ce-n" aria-hidden="true" title={t("Порядковый номер сигнатуры: карта не хранит строки")}>{i + 1}</span>
                <code>{highlight(signature).map((token, j) => token.cls === "txt" ? token.text : <span key={j} className={`ds-rm-syn-${token.cls}`}>{token.text}</span>)}</code>
                <span className="ds-rm-ce-kind">{kinds?.[i] ?? ""}</span>
              </div>
            )) : <p className="ds-rm-note">{t("Сигнатур нет")}</p>}
        </div>
      </div>
      <div className="ds-rm-rels" id="repo-relations" data-scroll="list">
        <div className="ds-rm-rel-col"><span className="ds-rm-label">{t("Исходящие ({count})", { count: rel.out.length })}</span><RelationList edges={rel.out} side="target" onSelect={onSelect} /></div>
        <div className="ds-rm-rel-col"><span className="ds-rm-label">{t("Входящие ({count})", { count: rel.in.length })}</span><RelationList edges={rel.in} side="source" onSelect={onSelect} /></div>
      </div>
    </section>
  );
}

export function FilesTab({ map, facts, taskMode, groups, leftMode, onLeftMode, selected, onSelect, onGraph, query, onQuery }: {
  map: RepoMap | null; facts: RepoMapFacts; taskMode: boolean; groups: TaskGroup[] | null;
  leftMode: LeftMode; onLeftMode: (mode: LeftMode) => void; selected: string | null; onSelect: (path: string) => void;
  onGraph: (path: string) => void; query: string; onQuery: (query: string) => void;
}) {
  const { t } = useI18n();
  const needle = query.trim().toLowerCase();
  const filtered = groups?.map((g) => ({ ...g, rows: g.rows.filter((r) => !needle || r.path.toLowerCase().includes(needle)) })).filter((g) => g.rows.length) ?? null;
  const hubRows = map ? hubs(map).filter((h) => !needle || h.path.toLowerCase().includes(needle)) : [];
  let list: ReactNode;
  if (leftMode === "map") {
    if (taskMode) list = filtered === null ? <p className="ds-rm-note">{t("Карта задачи не прочитана")}</p>
      : filtered.length ? <TaskList groups={filtered} selected={selected} onSelect={onSelect} /> : <p className="ds-rm-note">{t("Файлов нет")}</p>;
    else list = !map ? <p className="ds-rm-note">{t("Кэша карты для HEAD нет")}</p> : hubRows.length ? (
      <div role="group" aria-label={t("По входящим связям")} data-group="hubs">
        <div className="ds-rm-grp"><span>{t("По входящим связям")}</span><span>{hubRows.length}</span></div>
        {hubRows.map((hub, i) => <Row key={hub.path} path={hub.path} active={hub.path === selected} no={i + 1} status={t("входящих {count}", { count: hub.incoming })} onSelect={onSelect} />)}
      </div>
    ) : <p className="ds-rm-note">{t("Файлов нет")}</p>;
  } else if (!map) list = <p className="ds-rm-note">{t("Кэша карты для HEAD нет")}</p>;
  else if (leftMode === "tree") list = <Tree map={map} query={needle} selected={selected} onSelect={onSelect} />;
  else list = <Symbols map={map} kinds={derivedFor(facts, map) ? facts.symbol_kinds : null} query={needle} selected={selected} onSelect={onSelect} />;
  const modes: [LeftMode, string][] = [["map", taskMode ? "Карта" : "Хабы"], ["tree", "Дерево"], ["symbols", "Символы"]];
  return (
    <div className="ds-rm-split-files">
      <section className="ds-panel ds-rm-island ds-rm-left" id="repo-files" aria-label={t("Модули и файлы")}>
        <div className="ds-rm-head ds-rm-head-one">
          <h2 className="ds-rm-h">{t("Модули и файлы")}</h2>
          <div className="ds-rm-seg" role="group" aria-label={t("Вид списка")} id="repo-left-mode">
            {modes.map(([id, label]) => <button key={id} type="button" aria-pressed={leftMode === id} onClick={() => onLeftMode(id)}>{t(label)}</button>)}
          </div>
        </div>
        <label className="ds-rm-search">
          <svg className="ds-rm-glyph" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
          <input type="search" aria-label={t("Поиск файла, пути или символа")} placeholder={t("Поиск файла, пути или символа…")} value={query} onChange={(e) => onQuery(e.target.value)} />
        </label>
        <div className="ds-rm-list" data-scroll="list" role="region" tabIndex={0} aria-label={t("Список файлов")} id="repo-list">{list}</div>
        <Coverage facts={facts} map={map} />
      </section>
      <FileDetail map={map} facts={facts} path={selected} groups={groups} taskMode={taskMode} onSelect={onSelect} onGraph={onGraph} />
    </div>
  );
}
