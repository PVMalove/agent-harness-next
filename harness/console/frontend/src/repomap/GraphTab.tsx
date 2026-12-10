/* «Граф связей и хабы» of Repo Map (R11): the three-zone dependency graph of the general map
   (entry points, the core of referenced files, files with parser errors and documents) with
   directed edges coloured by confidence, the edge table under a confidence filter, and the hubs,
   diagnostics, map contract and parser provenance. A node selects its file; «Открыть →» goes back
   to «Файлы и символы». */
import { useState } from "react";
import { useI18n } from "../i18n";
import type { RepoMap, RepoMapFacts } from "../ws/repoMap";
import { confidenceTone, countBy, derivedFor, fileName, graphNodes, hubs, KIND_SHORT } from "./model";
import type { GraphNode } from "./model";

const ZONES: readonly [number, number, string][] = [[10, 192, "01 · Точки входа"], [284, 202, "02 · Ядро / хабы"], [568, 182, "03 · Ошибки / docs"]];
const NODE_H = 46;
const GAP = 6;
type Filter = "all" | "high" | "medium" | "low";

/** Node boxes: the zone column, stacked from the top of the lane. */
function layout(nodes: GraphNode[]): Map<string, { x: number; y: number; w: number; node: GraphNode }> {
  const boxes = new Map<string, { x: number; y: number; w: number; node: GraphNode }>();
  for (const zone of [0, 1, 2] as const) {
    const [x, w] = ZONES[zone]!;
    nodes.filter((n) => n.zone === zone).forEach((node, i) => boxes.set(node.path, { x: x + 10, y: 36 + i * (NODE_H + GAP), w: w - 20, node }));
  }
  return boxes;
}

const short = (path: string, room: number) => (path.length > room ? `…${path.slice(-(room - 1))}` : path);

function Graph({ map, filter, selected, onSelect }: { map: RepoMap; filter: Filter; selected: string | null; onSelect: (path: string) => void }) {
  const { t } = useI18n();
  const nodes = graphNodes(map);
  const boxes = layout(nodes);
  const height = Math.max(...[0, 1, 2].map((z) => nodes.filter((n) => n.zone === z).length), 1) * (NODE_H + GAP) + 64;
  const seen = new Set<string>();
  const edges = map.edges.filter((e) => boxes.has(e.source) && boxes.has(e.target) && e.source !== e.target &&
    (filter === "all" || e.confidence === filter)).filter((e) => {
    const key = `${e.source}\u0000${e.target}\u0000${e.kind}`;
    return !seen.has(key) && (seen.add(key), true);
  });
  return (
    <div className="ds-rm-stage" id="repo-graph">
      <svg className="ds-rm-svg" viewBox={`0 0 760 ${height}`} role="group" aria-label={t("Граф зависимостей модулей")}>
        <defs>
          {(["ok", "warn", "idle"] as const).map((tone) => (
            <marker key={tone} id={`rm-g-${tone}`} viewBox="0 0 8 7" refX="6.5" refY="3.5" markerWidth="6.5" markerHeight="6.5" orient="auto"><path className={`ds-rm-arrow-${tone}`} d="M0 0.7 7 3.5 0 6.3z" /></marker>
          ))}
        </defs>
        {ZONES.map(([x, w, label]) => (
          <g key={label}>
            <rect className="ds-rm-d-lane" x={x} y="8" width={w} height={height - 30} rx="13" />
            <text className="ds-rm-d-lane-lbl" x={x + 12} y="25">{t(label)}</text>
          </g>
        ))}
        {edges.map((edge, i) => {
          const a = boxes.get(edge.source)!;
          const b = boxes.get(edge.target)!;
          const tone = confidenceTone(edge.confidence);
          const forward = a.x < b.x;
          const sameColumn = a.x === b.x;
          const x1 = sameColumn ? a.x + a.w : forward ? a.x + a.w : a.x;
          const x2 = sameColumn ? b.x + b.w : forward ? b.x : b.x + b.w;
          const y1 = a.y + NODE_H / 2 + (i % 3) * 4 - 4;
          const y2 = b.y + NODE_H / 2 + (i % 3) * 4 - 4;
          const bend = sameColumn ? x1 + 40 : (x1 + x2) / 2;
          const d = sameColumn ? `M ${x1} ${y1} C ${bend} ${y1} ${bend} ${y2} ${x2 + 2} ${y2}` : `M ${x1} ${y1} C ${bend} ${y1} ${bend} ${y2} ${x2 + (forward ? -2 : 2)} ${y2}`;
          const hot = selected !== null && (edge.source === selected || edge.target === selected);
          return (
            <path key={i} className={`ds-rm-g-edge ds-rm-g-${tone}${hot ? " ds-rm-g-hot" : ""}`} d={d} markerEnd={`url(#rm-g-${tone})`}>
              <title>{`${edge.source} → ${edge.target} · ${edge.kind} · ${edge.confidence}`}</title>
            </path>
          );
        })}
        {[...boxes.values()].map(({ x, y, w, node }) => {
          const broken = node.status !== undefined && node.status !== "ok";
          const room = Math.floor((w - 30) / 6.6);
          return (
            <g key={node.path} className={`ds-rm-g-node${broken ? " ds-rm-g-err" : ""}`} role="button" tabIndex={0} data-path={node.path}
              aria-pressed={node.path === selected} onClick={() => onSelect(node.path)}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(node.path); } }}>
              {/* The SVG title names the node by its full path; an aria-label would not contain the
                  shortened caption (axe label-content-name-mismatch). */}
              <title>{node.path}</title>
              <rect x={x} y={y} width={w} height={NODE_H} rx="11" />
              <circle className={`ds-rm-d-dot-${broken ? "err" : node.incoming > 1 ? "ok" : "idle"}`} cx={x + 13} cy={y + 17} r="3.6" />
              <text className="ds-rm-d-t ds-rm-mono" x={x + 23} y={y + 21}>{short(fileName(node.path), room)}</text>
              <text className="ds-rm-d-m" x={x + 13} y={y + 37}>{broken ? node.status : `in: ${node.incoming} · out: ${node.outgoing}`}</text>
            </g>
          );
        })}
      </svg>
      {!nodes.length && <p className="ds-rm-note">{t("связей нет")}</p>}
    </div>
  );
}

export function GraphTab({ facts, map, selected, onSelect, onOpen }: {
  facts: RepoMapFacts; map: RepoMap | null; selected: string | null; onSelect: (path: string) => void; onOpen: (path: string) => void;
}) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<Filter>("all");
  if (!map) return <section className="ds-panel ds-rm-island" id="repo-graph-empty"><p className="ds-rm-note">{t(facts.head ? "Кэша карты для HEAD нет" : "HEAD не найден")}</p></section>;
  const levels = Object.fromEntries(countBy(map.edges, (e) => e.confidence));
  const filters: [Filter, string][] = [["all", `${t("Все")} ${map.edges.length}`], ["high", `high ${levels.high ?? 0}`], ["medium", `med ${levels.medium ?? 0}`], ["low", `low ${levels.low ?? 0}`]];
  const shown = map.edges.filter((e) => filter === "all" || e.confidence === filter);
  const top = hubs(map).filter((h) => h.incoming > 0).slice(0, 5);
  const most = top[0]?.incoming ?? 1;
  const broken = map.files.filter((f) => f.parser_status !== undefined && f.parser_status !== "ok");
  const p = map.parser_provenance;
  const str = (value: unknown) => (typeof value === "string" || typeof value === "number" ? String(value) : null);
  const grammars = Array.isArray(p.grammars) ? (p.grammars as { name?: unknown; abi?: unknown }[]) : [];
  const budget = typeof p.max_tokens === "number" ? p.max_tokens : null;
  const python = (str(p.python_tag) ?? "").replace(/^cp(\d)(\d+)$/, "Python $1.$2");
  const coverage = derivedFor(facts, map) ? facts.coverage : null;
  return (
    <div className="ds-rm-split-graph">
      <section className="ds-panel ds-rm-island" id="repo-graph-panel" aria-label={t("Граф зависимостей модулей")}>
        <div className="ds-rm-head">
          <h2 className="ds-rm-h">{t("Граф зависимостей модулей")}</h2>
          <div className="ds-rm-seg" role="group" aria-label={t("Уровень уверенности")} id="repo-confidence">
            {filters.map(([id, label]) => <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
          </div>
        </div>
        <Graph map={map} filter={filter} selected={selected} onSelect={onSelect} />
        <div className="ds-rm-legend" aria-hidden="true">
          <span><i className="ds-dot ds-dot-ok" />high (import)</span><span><i className="ds-dot ds-dot-warn" />medium (unique-name-ref)</span>
          <span><i className="ds-dot ds-dot-idle" />low (ambiguous)</span><span className="ds-rm-legend-end">{t("клик по узлу выделяет связи")}</span>
        </div>
        <div className="ds-rm-table-wrap" data-scroll="list" role="region" tabIndex={0} aria-label={t("Связи")}>
          <table className="ds-rm-table" id="repo-edges">
            <colgroup><col className="ds-rm-col-path" /><col className="ds-rm-col-path" /><col /><col /></colgroup>
            <thead><tr><th>{t("Откуда")}</th><th>{t("Куда")}</th><th>{t("Тип связи")}</th><th>{t("Уровень")}</th></tr></thead>
            <tbody>
              {shown.map((edge, i) => {
                const tone = confidenceTone(edge.confidence);
                return (
                  <tr key={i} className={selected !== null && (edge.source === selected || edge.target === selected) ? "ds-rm-hi" : undefined}>
                    <td title={edge.source}><b>{edge.source}</b></td><td title={edge.target}>{edge.target}</td><td className="ds-rm-faint">{KIND_SHORT[edge.kind as keyof typeof KIND_SHORT] ?? edge.kind}</td>
                    <td><span className={`ds-rm-pill ds-rm-pill-xs ds-rm-${tone}`}>{edge.confidence}</span></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!shown.length && <p className="ds-rm-none">{t("связей нет")}</p>}
        </div>
      </section>
      <section className="ds-panel ds-rm-island" id="repo-hubs" aria-label={t("Хабы, диагностика и provenance")}>
        <div className="ds-rm-head">
          <h2 className="ds-rm-h">{t("Хабы, диагностика и provenance")}</h2>
          <span className="ds-rm-faint ds-rm-mono">schema v{map.schema_version}{str(p.policy_mode) ? ` · ${str(p.policy_mode)}` : ""}</span>
        </div>
        <div className="ds-rm-block">
          <span className="ds-rm-label">{t("Топ-хабы (входящие файлы)")}</span>
          {top.length ? top.map((hub) => (
            <button type="button" className="ds-rm-hub" key={hub.path} title={hub.path} onClick={() => onOpen(hub.path)}>
              <b className="ds-rm-mono">{hub.path}</b>
              <span className="ds-rm-hub-track"><i style={{ width: `${(hub.incoming / most) * 100}%` }} /></span>
              <b className="ds-rm-mono">{t("{count} вх.", { count: hub.incoming })}</b>
            </button>
          )) : <p className="ds-rm-none">{t("связей нет")}</p>}
        </div>
        <div className="ds-rm-block ds-rm-sep">
          <span className="ds-rm-label">{t("Диагностика и языки")}</span>
          {broken.map((file) => (
            <div className="ds-rm-diag" key={file.path}>
              <span><b className="ds-rm-mono">{file.path}</b> · {file.parser_status}</span>
              <button type="button" className="ds-btn ds-btn-sm" onClick={() => onOpen(file.path)}>{t("Открыть →")}</button>
            </div>
          ))}
          <div className="ds-rm-lang">
            <span>{t("Языки")}: <b className="ds-rm-mono">{Object.entries(facts.language_files).map(([name, n]) => `${name} (${n})`).join(", ") || "—"}</b></span>
            <span className="ds-rm-faint ds-rm-mono">{coverage ? `docs ${coverage.docs} · ${t("искл.")} ${coverage.excluded ?? "—"}` : ""}</span>
          </div>
        </div>
        <div className="ds-rm-block ds-rm-sep">
          <span className="ds-rm-label">{t("Контракт и бюджет карты")}</span>
          <dl className="ds-rm-kv">
            <div className="ds-rm-kv-cell"><dt>{t("Режим / Tier")}</dt><dd>{facts.tier.tier} · tier_used: {map.tier}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Бюджет карты")}</dt><dd>{map.estimated_tokens} / {budget ?? "—"} tok{budget ? ` (${Math.round((map.estimated_tokens / budget) * 100)}%)` : ""}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("RAG-индекс")}</dt><dd className={facts.memory.indexed === null ? "ds-rm-faint" : "ds-rm-ok"}>{facts.memory.indexed === null ? t("индекса нет") : `FTS5 · ${facts.memory.indexed} (≤${facts.memory.max_tokens ?? "—"})`}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Снимок HEAD")}</dt><dd>{map.commit.slice(0, 8)} · v{map.schema_version}</dd></div>
          </dl>
        </div>
        <div className="ds-rm-block ds-rm-sep ds-rm-bottom">
          <span className="ds-rm-label">{t("Provenance парсера")}</span>
          <dl className="ds-rm-kv">
            <div className="ds-rm-kv-cell"><dt>Bundle / Policy</dt><dd>{[str(p.bundle_source) ?? map.parser, str(p.policy_mode)].filter(Boolean).join(" · ")}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Платформа")}</dt><dd>{[python, str(p.platform_tag)].filter(Boolean).join(" · ") || "—"}</dd></div>
            <div className="ds-rm-kv-cell"><dt>tree-sitter</dt><dd>{[str(p.core_version), ...grammars.map((g) => `${String(g.name)} ABI ${String(g.abi)}`)].filter(Boolean).join(" · ") || "—"}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Лимиты")}</dt><dd>{[str(p.max_files) && t("{count} ф.", { count: str(p.max_files)! }), str(p.max_file_bytes) && `${str(p.max_file_bytes)} B`, str(p.timeout_seconds) && `${str(p.timeout_seconds)}с`].filter(Boolean).join(" · ") || "—"}</dd></div>
          </dl>
        </div>
      </section>
    </div>
  );
}
