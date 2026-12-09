/* «RAG-память» of Repo Map (R11): the ADR 0010 loop of project memory in a Context Package (the
   corpus and its derived FTS5 index in the main checkout, then the offline selection of pointers),
   the memory policy with its sources and invariants, and the pointers of the index with a literal
   filter. The facts are memory_status of repo_map.snapshot (the index's `documents` rows, never a
   document text) and, in «По задаче», the pointers the chosen Context Package froze. The CLI
   commands are only copied: the page runs none of them. */
import { useState } from "react";
import { useCopy } from "../project/bits";
import { useI18n } from "../i18n";
import type { ContextMap } from "../ws/contextMap";
import type { RepoMapFacts } from "../ws/repoMap";
import type { Tone } from "./model";

/** The source types of the memory policy (harness/memory/policy.py) and what each reads. */
const SOURCES: readonly [string, string][] = [
  ["adr", "docs/adr/*.md · allowlist"],
  ["glossary", "CONTEXT.md / термины"],
  ["task_archive", "тикеты / PR (sync)"],
  ["qa_finding", "санитизированные находки"],
  ["ledger", "проекция gen v3"],
  ["completion_report", "lessons (не подтверждено)"],
];
/** The invariants ADR 0010 fixes for every memory read. */
const INVARIANTS: readonly [string, boolean][] = [
  ["read-only в worktree", true],
  ["0 сетевых вызовов", true],
  ["freshness по source_hash", true],
  ["opt-out: --no-memory", false],
];

export function memoryState(memory: RepoMapFacts["memory"]): { tone: Tone; text: string } {
  if (memory.problem) return { tone: "err", text: "ошибка памяти" };
  if (!memory.enabled) return { tone: "idle", text: "память выключена" };
  if (!memory.active) return { tone: "warn", text: "память не читает источники" };
  return { tone: "ok", text: "FTS5 + BM25 активен" };
}

function Pipeline({ memory }: { memory: RepoMapFacts["memory"] }) {
  const { t } = useI18n();
  const live = memory.active && memory.indexed !== null;
  const corpus = Object.entries(memory.by_source).map(([kind, n]) => `${n} ${kind}`).join(" · ") || "—";
  const box = (on: boolean) => `ds-rm-d-box ${on ? "ds-rm-d-on" : "ds-rm-d-off"}`;
  return (
    <div className="ds-rm-stage" role="region" tabIndex={0} aria-label={t("Двухзонная диаграмма RAG-памяти ADR 0010")}>
      <svg className="ds-rm-svg" viewBox="0 0 1240 202" role="img" aria-label={t("Двухзонная диаграмма RAG-памяти ADR 0010")}>
        <defs>
          <marker id="rm-arrow-ok" viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6.5" markerHeight="6.5" orient="auto"><path className="ds-rm-arrow-ok" d="M0 0.7 7 3.5 0 6.3z" /></marker>
          <marker id="rm-arrow-idle" viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6" markerHeight="6" orient="auto"><path className="ds-rm-arrow-idle" d="M0 0.7 7 3.5 0 6.3z" /></marker>
        </defs>
        <rect className="ds-rm-d-lane" x="8" y="28" width="576" height="164" rx="14" />
        <text className="ds-rm-d-lane-lbl" x="22" y="46">{t("01 · Корпус и производный индекс (main checkout)")}</text>
        <rect className="ds-rm-d-lane" x="606" y="28" width="626" height="164" rx="14" />
        <text className="ds-rm-d-lane-lbl" x="620" y="46">{t("02 · Ранжирование и Context Package (strict offline)")}</text>
        <path className={live ? "ds-rm-d-edge" : "ds-rm-d-edge-opt"} d="M 262 86 L 314 86" markerEnd={`url(#rm-arrow-${live ? "ok" : "idle"})`} />
        {live && <path className="ds-rm-d-edge-live" d="M 262 86 L 310 86" />}
        <path className={live ? "ds-rm-d-edge" : "ds-rm-d-edge-opt"} d="M 568 86 L 626 86" markerEnd={`url(#rm-arrow-${live ? "ok" : "idle"})`} />
        {live && <path className="ds-rm-d-edge-live" d="M 568 86 L 622 86" />}
        <path className={live ? "ds-rm-d-edge" : "ds-rm-d-edge-opt"} d="M 890 108 L 946 108" markerEnd={`url(#rm-arrow-${live ? "ok" : "idle"})`} />
        {live && <path className="ds-rm-d-edge-live" d="M 890 108 L 942 108" />}
        <path className="ds-rm-d-edge-opt" d="M 262 148 L 314 148" markerEnd="url(#rm-arrow-idle)" />
        <path className="ds-rm-d-edge-opt" d="M 568 148 L 590 148 Q 598 148 598 140 L 598 128 Q 598 120 606 120 L 626 120" markerEnd="url(#rm-arrow-idle)" />
        <path className="ds-rm-d-edge-opt" d="M 1084 56 L 1084 18 Q 1084 11 1076 11 L 148 11 Q 140 11 140 18 L 140 54" markerEnd="url(#rm-arrow-idle)" />
        <g className="ds-rm-d-tag"><rect x="430" y="2" width="380" height="18" rx="9" /><text x="620" y="15" textAnchor="middle">{t("← freshness сверяет source_hash исходников, а не индекс")}</text></g>

        <rect className={box(memory.enabled)} x="20" y="56" width="242" height="122" rx="12" />
        <circle className={`ds-rm-d-dot-${memory.enabled ? "ok" : "idle"}`} cx="35" cy="76" r="4" />
        <text className="ds-rm-d-t" x="47" y="81">{t("Корпус источников")}</text>
        <text className="ds-rm-d-s" x="35" y="103">deny-by-default · allow_paths</text>
        <text className="ds-rm-d-s" x="35" y="121">{t("redact_rules + санитизация")}</text>
        <text className="ds-rm-d-m" x="35" y="148">{corpus}</text>
        <text className="ds-rm-d-m" x="35" y="166">{t("ленивый ingest по content-hash")}</text>

        <rect className={box(live)} x="316" y="56" width="252" height="66" rx="11" />
        <circle className={`ds-rm-d-dot-${live ? "ok" : "idle"}`} cx="331" cy="76" r="4" />
        <text className="ds-rm-d-t" x="343" y="81">SQLite FTS5 + BM25</text>
        <text className="ds-rm-d-s" x="331" y="101">mode=ro · literal OR · worktree ro</text>
        <text className="ds-rm-d-m" x="331" y="116">{memory.indexed === null ? t("индекса нет") : t("{count} документов в индексе", { count: memory.indexed })}</text>

        <rect className="ds-rm-d-box ds-rm-d-opt" x="316" y="130" width="252" height="48" rx="10" />
        <circle className="ds-rm-d-dot-idle" cx="331" cy="148" r="3.6" />
        <text className="ds-rm-d-s ds-rm-d-strong" x="343" y="153">sqlite-vec + embeddings</text>
        <text className="ds-rm-d-m" x="331" y="170">{t("второй срез · после гейта recall@k")}</text>

        <rect className={box(live)} x="628" y="56" width="262" height="122" rx="12" />
        <circle className={`ds-rm-d-dot-${live ? "ok" : "idle"}`} cx="643" cy="76" r="4" />
        <text className="ds-rm-d-t" x="655" y="81">{t("Отбор и квоты")}</text>
        <text className="ds-rm-d-s" x="643" y="103">top_k: {memory.top_k ?? "—"} · {t("потолок")}: {memory.max_tokens === null ? "—" : `≤ ${memory.max_tokens}`} tok</text>
        <text className="ds-rm-d-s" x="643" y="121">{t("квоты по типу · без superseded")}</text>
        <text className="ds-rm-d-m" x="643" y="148">{t("min_similarity (для вектора)")}</text>
        <text className="ds-rm-d-m" x="643" y="166">history_to_verify: true</text>

        <rect className={box(live)} x="948" y="56" width="272" height="122" rx="12" />
        <circle className={`ds-rm-d-dot-${live ? "ok" : "idle"}`} cx="963" cy="76" r="4" />
        <text className="ds-rm-d-t" x="975" y="81">Context Package</text>
        <text className="ds-rm-d-s" x="963" y="103">{t("замороженные указатели (без текста)")}</text>
        <text className="ds-rm-d-s" x="963" y="121">title · status · path · source_hash</text>
        <text className="ds-rm-d-m" x="963" y="148">{t("детерминирован и immutable")}</text>
        <text className="ds-rm-d-m" x="963" y="166">opt-out: --no-memory</text>
      </svg>
    </div>
  );
}

const text = (value: unknown): string => (typeof value === "string" ? value : value === null || value === undefined ? "" : JSON.stringify(value));

export function MemoryTab({ facts, task }: { facts: RepoMapFacts; task: ContextMap | null }) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [copied, copy] = useCopy();
  const memory = facts.memory;
  const state = memoryState(memory);
  const needle = query.trim().toLowerCase();
  const hits = memory.documents.filter((d) => !needle || [d.title, d.path, d.source_type, d.status].some((f) => f.toLowerCase().includes(needle)));
  const pointers = (task?.memory.pointers ?? []).filter((p) => !needle || [p.title, p.path, p.source_type, p.inclusion_reason].some((f) => text(f).toLowerCase().includes(needle)));
  const commands = ["harness memory rebuild .", `harness memory search . "${query.trim() || "fts5"}"`, "harness memory sync .", "harness memory eval ."];
  const corpus = Object.entries(memory.by_source).map(([kind, n]) => `${n} ${kind}`).join(" · ");
  return (
    <>
      <section className="ds-panel ds-rm-island ds-rm-flow" id="repo-memory-flow" aria-label={t("Контур RAG-памяти в Context Package (ADR 0010)")}>
        <div className="ds-rm-head ds-rm-head-one">
          <div className="ds-rm-head-l">
            <h2 className="ds-rm-h">{t("Контур RAG-памяти в Context Package (ADR 0010)")}</h2>
            <span className={`ds-rm-pill ds-rm-${state.tone}`}><i className={`ds-dot ds-dot-${state.tone}`} aria-hidden="true" />{t(state.text)}</span>
            <span className="ds-rm-pill"><i className="ds-dot ds-dot-idle" aria-hidden="true" />{t("sqlite-vec · второй срез")}</span>
          </div>
          <span className="ds-rm-faint ds-rm-mono">{t("выводимый кэш · offline · только указатели")}</span>
        </div>
        <Pipeline memory={memory} />
      </section>
      <div className="ds-rm-split-even">
        <section className="ds-panel ds-rm-island" id="repo-memory-policy" aria-label={t("Политика и корпус памяти (memory_policy)")}>
          <div className="ds-rm-head">
            <h2 className="ds-rm-h">{t("Политика и корпус памяти (memory_policy)")}</h2>
            <span className={`ds-rm-pill ds-rm-${state.tone}`}><i className={`ds-dot ds-dot-${state.tone}`} aria-hidden="true" />{memory.active ? `${t("активна")}${corpus ? ` · ${corpus}` : ""}` : t(state.text)}</span>
          </div>
          {(memory.problem || memory.inactive) && <p className="ds-rm-alert" role="status">{memory.problem || t("Память включена, но не читает источники: {why}", { why: t(memory.inactive) })}</p>}
          <dl className="ds-rm-kv ds-rm-kv-3">
            <div className="ds-rm-kv-cell"><dt>memory.index</dt><dd className={memory.indexed === null ? "ds-rm-faint" : "ds-rm-ok"}>{memory.indexed === null ? t("индекса нет") : `ok · FTS5 (${memory.indexed})`}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Источники")}</dt><dd>{memory.source_types.join(", ") || "—"}</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Лимиты")}</dt><dd>top_k {memory.top_k ?? "—"} · {memory.max_tokens ?? "—"} tok</dd></div>
          </dl>
          <div className="ds-rm-src-grid" id="repo-memory-sources">
            {SOURCES.map(([kind, note]) => {
              const on = memory.source_types.includes(kind);
              const count = memory.by_source[kind];
              return (
                <div className={`ds-rm-src${on ? " ds-rm-src-on" : ""}`} key={kind} data-source={kind}>
                  <div className="ds-rm-src-top"><span>{kind}</span><span className={`ds-rm-pill ds-rm-pill-xs${on ? " ds-rm-ok" : ""}`}>{on ? `${count ?? 0} ${kind}` : t("выкл")}</span></div>
                  <small>{t(note)}</small>
                </div>
              );
            })}
          </div>
          <div className="ds-rm-block">
            <span className="ds-rm-label">{t("Инварианты ADR 0010")}</span>
            <div className="ds-rm-chips">{INVARIANTS.map(([label, dot]) => <span className="ds-rm-chip" key={label}>{dot && <i className="ds-dot ds-dot-ok" aria-hidden="true" />}{t(label)}</span>)}</div>
          </div>
          <dl className="ds-rm-kv ds-rm-bottom">
            <div className="ds-rm-kv-cell"><dt>{t("Кэш (main · worktree ro)")}</dt><dd>.harness/.sandboxes/cache/memory/</dd></div>
            <div className="ds-rm-kv-cell"><dt>{t("Снапшот трекера (sync)")}</dt><dd>.harness/.sandboxes/memory/snapshot/</dd></div>
          </dl>
        </section>
        <section className="ds-panel ds-rm-island" id="repo-memory-pointers" aria-label={t("Указатели памяти (FTS5)")}>
          <div className="ds-rm-head">
            <div className="ds-rm-head-l">
              <h2 className="ds-rm-h">{t("Указатели памяти (FTS5)")}</h2>
              <span className="ds-rm-pill"><i className="ds-dot ds-dot-ok" aria-hidden="true" />{t("read-only превью")}</span>
            </div>
            <span className="ds-rm-faint ds-rm-mono" id="repo-memory-count">{hits.length} / {memory.indexed ?? memory.documents.length}</span>
          </div>
          <label className="ds-rm-search">
            <svg className="ds-rm-glyph" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
            <input type="search" aria-label={t("Литеральный фильтр указателей")} placeholder={t("Литеральный фильтр (title, path, тип)…")} value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <div className="ds-rm-ptrs" data-scroll="list" role="region" tabIndex={0} aria-label={t("Указатели памяти")}>
            {task && (
              <div role="group" aria-label={t("В Context Package задачи")} data-group="package">
                <div className="ds-rm-grp"><span>{t("В Context Package задачи")}</span><span>{pointers.length}</span></div>
                {pointers.length ? pointers.map((p, i) => (
                  <div className="ds-rm-ptr" key={`p${i}`}>
                    <div className="ds-rm-ptr-top"><b>{text(p.title) || text(p.path)}</b><span className="ds-rm-pill ds-rm-pill-xs ds-rm-ok">{text(p.source_type)}</span></div>
                    <div className="ds-rm-ptr-meta"><span>{text(p.path)}</span><span>{text(p.inclusion_reason)}</span></div>
                  </div>
                )) : <p className="ds-rm-none">{task.memory.status ? t("Пакет не заморозил указателей · {status}", { status: task.memory.status }) : t("Пакет не заморозил указателей")}</p>}
              </div>
            )}
            <div role="group" aria-label={t("Индекс памяти")} data-group="index">
              {task && <div className="ds-rm-grp"><span>{t("Индекс памяти")}</span><span>{hits.length}</span></div>}
              {hits.map((d) => (
                <div className="ds-rm-ptr" key={d.path} data-path={d.path}>
                  <div className="ds-rm-ptr-top"><b>{d.title}</b><span className="ds-rm-pill ds-rm-pill-xs ds-rm-ok">{d.source_type}</span></div>
                  <div className="ds-rm-ptr-meta"><span>{d.path}</span><span>hash:{d.source_hash.slice(0, 8)}</span><span>{d.status}</span></div>
                </div>
              ))}
              {!hits.length && <p className="ds-rm-none">{memory.indexed === null ? t("Индекса памяти нет: соберите его командой harness memory build .") : t("Совпадений нет")}</p>}
              {memory.indexed !== null && memory.documents.length < memory.indexed && !needle && (
                <p className="ds-rm-none">{t("Показаны первые {shown} из {total} документов индекса", { shown: memory.documents.length, total: memory.indexed })}</p>
              )}
            </div>
          </div>
          <div className="ds-rm-cli" id="repo-memory-cli">
            {commands.map((command) => (
              <button type="button" className="ds-rm-cli-btn" key={command} title={command} onClick={() => void copy(command)}>
                <code>{command}</code><span className="ds-rm-faint">{copied === command ? t("скопировано") : t("копир.")}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
    </>
  );
}
