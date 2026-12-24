/* «Обзор и контур» of the Harness page (v4 R10): the installation rows, the attention signals,
   the ledger usage and the execution loop. Every fact is a field of harness.overview. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { Loading, Panel } from "../ds";
import type { HarnessOverview } from "../ws/screens";
import { storeSchemaSummary, storeVersionLabel } from "../ws/types";
import { signals } from "./model";
import type { Go, Tone } from "./model";

type Translate = (text: string, values?: Record<string, string | number>) => string;

/** A dot and a word: the word carries the state, the dot only repeats it. */
export function Pill({ tone, children, id, dot = true }: { tone: Tone | "plain"; children: ReactNode; id?: string; dot?: boolean }) {
  return (
    <span id={id} className={`ds-hx-pill ds-hx-${tone}`}>
      {tone !== "plain" && dot && <i className={`ds-dot ds-dot-${tone === "idle" ? "idle" : tone}`} aria-hidden="true" />}
      {children}
    </span>
  );
}

interface Row {
  name: string;
  detail: string;
  value: string;
  pill: string;
  tone: Tone;
}

/** The five installation rows; the hook policy is not part of harness.overview (Diagnostics). */
export function installRows(overview: HarnessOverview, t: Translate, word: (state: string) => string): Row[] {
  const { state, store } = overview;
  const current = state.installed_version === overview.package_version;
  const clean = overview.drift === "clean";
  return [
    { name: "Harness package", detail: t("доступно {version}", { version: overview.package_version }), value: state.installed_version, pill: word(current ? "current" : "outdated"), tone: current ? "ok" : "warn" },
    { name: "Skills snapshot", detail: `drift ${overview.drift_files ?? "—"} · ${t("{count} управляемых файлов", { count: state.managed_files })}`, value: String(state.skills), pill: word(clean ? "clean" : "drift"), tone: clean ? "ok" : "warn" },
    { name: "Managed files", detail: `.harness/harness.lock · ${t("пакетные файлы")}`, value: String(state.managed_files), pill: word("ok"), tone: "ok" },
    {
      name: "Runtime store",
      detail: store
        ? [store.db_schema != null && store.schema != null ? `ledger v${store.schema}` : null, store.generation ?? "generation —", `audit ${store.audit_records ?? "—"}`].filter(Boolean).join(" · ")
        : t("Хранилище состояния не найдено"),
      value: storeVersionLabel(store) ?? "—",
      pill: store ? store.authority : t("нет данных"),
      tone: store ? "ok" : "idle",
    },
    { name: "harness.lock", detail: t("последняя фиксация установки"), value: state.updated_at || "—", pill: word(state.updated_at ? "ok" : "missing"), tone: state.updated_at ? "ok" : "err" },
  ];
}

function InstallPanel({ overview }: { overview: HarnessOverview | null }) {
  const { t, state: word, section } = useI18n();
  const installed = overview?.state.installed ?? false;
  return (
    <Panel
      id="harness-install"
      className="ds-hx-panel"
      label={t("Установка и состав пакета")}
      title={<>{t("Установка и состав пакета")}{overview && <Pill tone={installed ? "ok" : "warn"}>{installed ? t("установлен") : t("не установлен")}</Pill>}</>}
      meta={overview && overview.state.capabilities.length > 0 ? <span className="ds-hx-mono" id="harness-capabilities">{overview.state.capabilities.join(" · ")}</span> : undefined}
    >
      {!overview ? <Loading label={t("Состояние харнесса загружается…")} />
        : !installed ? <p className="ds-hx-faint">{t("Харнесс не установлен: нет читаемого .harness/harness.lock.")}</p>
        : (
          <ul className="ds-hx-rows">
            {installRows(overview, t, word).map((row) => (
              <li className="ds-hx-item" key={row.name} data-row={row.name}>
                <i className={`ds-dot ds-dot-${row.tone}`} aria-hidden="true" />
                <span className="ds-hx-item-main"><b>{row.name}</b><small>{row.detail}</small></span>
                <span className="ds-hx-item-val">{row.value}</span>
                <Pill tone={row.tone} dot={false}>{row.pill}</Pill>
              </li>
            ))}
          </ul>
        )}
      <p className="ds-hx-foot">
        {t("Политика хуков не передаётся в")} <code>harness.overview</code> {t("и проверяется в")}{" "}
        <a href={href("diagnostics")}>«{section("Diagnostics")}»</a>.
      </p>
    </Panel>
  );
}

function AttentionPanel({ overview, onGo }: { overview: HarnessOverview | null; onGo: (go: Go) => void }) {
  const { t, state: word, plural } = useI18n();
  const items = overview ? signals(overview, t, word) : null;
  return (
    <Panel
      id="harness-attention"
      className="ds-hx-panel ds-hx-grow"
      scroll="list"
      fill
      title={t("Требует внимания")}
      meta={items === null ? undefined : items.length === 0
        ? <Pill tone="ok">{t("всё в порядке")}</Pill>
        : <Pill tone="warn">{plural(items.length, ["сигнал", "сигнала", "сигналов"], ["signal", "signals"])}</Pill>}
    >
      {items === null ? <Loading label={t("Состояние харнесса загружается…")} />
        : items.length === 0 ? <p className="ds-hx-faint">{t("Дрейфа нет, версия актуальна, адаптеры в порядке.")}</p>
        : (
          <ul className="ds-hx-rows">
            {items.map((item) => (
              <li className={`ds-hx-attn ds-hx-attn-${item.tone}`} key={item.key} data-signal={item.key}>
                <i className={`ds-dot ds-dot-${item.tone}`} aria-hidden="true" />
                <span className="ds-hx-item-main"><b>{item.title}</b><small>{item.text}</small></span>
                {item.go.kind === "href"
                  ? <a className="ds-btn ds-btn-sm" href={href(item.go.route)}>{item.label} →</a>
                  : <button className="ds-btn ds-btn-sm" type="button" onClick={() => onGo(item.go)}>{item.label} →</button>}
              </li>
            ))}
          </ul>
        )}
    </Panel>
  );
}

/** The ledger usage counters of harness.overview. */
export function UsageTiles({ overview }: { overview: HarnessOverview | null }) {
  const { t } = useI18n();
  const usage = overview?.usage ?? null;
  if (usage?.unavailable) return <p className="ds-hx-faint">{t("Ledger недоступен")}: {usage.unavailable}</p>;
  const tiles: [string, number | undefined][] = [
    ["Batch", usage?.batches],
    ["Dispatch", usage?.dispatches],
    [t("Отчёты"), usage?.reports],
    [t("Тикеты"), usage?.tickets],
  ];
  return (
    <div className="ds-hx-usage">
      {tiles.map(([label, value]) => (
        <div className="ds-hx-usage-tile" key={label}>
          <span>{label}</span>
          <b>{value ?? "—"}</b>
        </div>
      ))}
    </div>
  );
}

interface Node {
  title: string;
  caption: string;
  live: boolean;
}

/** The six links of the execution loop with what harness.overview says about each. */
export function loopNodes(overview: HarnessOverview | null, t: Translate, plural: (count: number, ru: readonly [string, string, string], en: readonly [string, string]) => string, number: (value: number) => string): Node[] {
  const state = overview?.state;
  const store = overview?.store ?? null;
  const runtime = overview?.runtime ?? null;
  const engine = overview?.containers ?? null;
  const supervisor = engine
    ? [[engine.engine, engine.version].filter(Boolean).join(" "), engine.rootless === null ? null : engine.rootless ? "rootless" : "rootful"].filter(Boolean).join(" · ")
    : "—";
  return [
    { title: "Python policy", caption: state ? `CLI · ${plural(state.skills, ["скилл", "скилла", "скиллов"], ["skill", "skills"])} · ${t("хуки")}` : "CLI", live: state?.installed ?? false },
    { title: t("IPC протокол"), caption: `WS v1 · ${t("запросы job")}`, live: overview !== null },
    {
      title: "Rust runtime",
      caption: runtime ? (runtime.state === "online" ? `serve · rev ${runtime.revision ?? "—"}` : t("не отвечает")) : "harness-runtime serve",
      live: runtime?.state === "online",
    },
    { title: "SQLite WAL", caption: store ? `${storeSchemaSummary(store) ?? "—"} · ${store.authority}` : "—", live: store?.schema != null || store?.db_schema != null },
    { title: "Supervisor", caption: supervisor, live: engine !== null && engine.info_problem === null },
    { title: "Audit chain", caption: store?.audit_records != null ? t("{count} записей", { count: number(store.audit_records) }) : "—", live: store?.audit_records != null },
  ];
}

const NODE_W = 176;
const NODE_STEP = 208;

function LoopPanel({ overview }: { overview: HarnessOverview | null }) {
  const { t, plural, language } = useI18n();
  const format = new Intl.NumberFormat(language);
  const nodes = loopNodes(overview, t, plural, (value) => format.format(value));
  const store = overview?.store ?? null;
  const cutover = store?.cutover_at ? `cutover ${/^\d{4}-\d{2}-\d{2}T/.test(store.cutover_at) ? store.cutover_at.slice(0, 10) : store.cutover_at}` : store?.authority === "file-ledger" ? t("cutover не выполнен") : null;
  const label = nodes.map((node) => `${node.title}: ${node.caption}`).join("; ");
  return (
    <Panel
      id="harness-loop"
      className="ds-hx-panel ds-hx-loop-panel"
      title={t("Контур Harness · архитектура исполнения")}
      meta={<span className="ds-hx-mono">Python policy → Rust runtime → {store?.authority ?? "—"}{cutover ? ` (${cutover})` : ""}</span>}
    >
      <div className="ds-hx-loop" data-scroll="list" tabIndex={0} role="region" aria-label={t("Контур Harness · архитектура исполнения")}>
        <svg className="ds-hx-loop-svg" viewBox="0 0 1240 86" role="img" aria-label={`${t("Контур исполнения Harness")}: ${label}`}>
          <defs>
            <marker id="ds-hx-arrow" viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0 0.7 7 3.5 0 6.3z" className="ds-hx-arrow" />
            </marker>
          </defs>
          {nodes.slice(0, -1).map((_, index) => {
            const x = 12 + NODE_W + index * NODE_STEP;
            return (
              <g key={`edge-${index}`}>
                <path className="ds-hx-edge" d={`M ${x} 43 L ${x + 28} 43`} markerEnd="url(#ds-hx-arrow)" />
                <path className="ds-hx-edge-live" d={`M ${x} 43 L ${x + 24} 43`} />
              </g>
            );
          })}
          {nodes.map((node, index) => {
            const x = 12 + index * NODE_STEP;
            return (
              <g key={node.title} className="ds-hx-node" data-live={node.live}>
                <rect className={node.live ? "ds-hx-box ds-hx-box-live" : "ds-hx-box"} x={x} y={13} width={NODE_W} height={60} rx={11} />
                <circle className={node.live ? "ds-hx-node-dot ds-hx-node-dot-live" : "ds-hx-node-dot"} cx={x + 15} cy={32} r={3.6} />
                <text className="ds-hx-node-title" x={x + 26} y={36} fontSize={12}>{node.title}</text>
                <text className="ds-hx-node-caption" x={x + 15} y={56} fontSize={10}>{node.caption}</text>
              </g>
            );
          })}
        </svg>
      </div>
    </Panel>
  );
}

export function OverviewTab({ overview, onGo }: { overview: HarnessOverview | null; onGo: (go: Go) => void }) {
  const { t } = useI18n();
  return (
    <>
      <div className="ds-hx-split ds-hx-split-ov">
        <InstallPanel overview={overview} />
        <div className="ds-hx-stack">
          <AttentionPanel overview={overview} onGo={onGo} />
          <Panel id="harness-usage" className="ds-hx-panel" title={t("Активность ledger (usage)")} meta={<span className="ds-hx-mono">harness.overview</span>}>
            <UsageTiles overview={overview} />
          </Panel>
        </div>
      </div>
      <LoopPanel overview={overview} />
    </>
  );
}
