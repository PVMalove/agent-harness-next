/* Home R1 (docs/rfc/web-console-v4.md §3): the «Топология и живые потоки» card. The structure of the
   Harness contour is fixed; every number on it is a fact of the snapshot or of the activity the
   console counted for that reply. A link moves only while events flow on it; a fact without a
   source reads "—" or "нет данных", never a sample value. */
import { useEffect, useState } from "react";
import type { KeyboardEvent } from "react";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { LINKS, ageText, linkFailing, linkShort, linkState, uptimeText } from "../routes/homeActivity";
import type { Link } from "../routes/homeActivity";
import type { HomeActivity, HomeSnapshot, StoreFacts } from "../ws/types";
import { storeSchemaSummary } from "../ws/types";

type Translate = (text: string, values?: Readonly<Record<string, string | number>>) => string;

type NodeId = "policy" | "ipc" | "runtime" | "sqlite" | "supervisor" | "audit" | "receipts";

interface NodeSpec {
  id: NodeId;
  title: string;
  icon: string;
  lane: string;
  /** The link whose counted rate is the node's metric and whose failure marks it; the runtime has
      none. The runtime shows its uptime and the supervisor its live workers instead of a rate. */
  link: Link | null;
  x: number;
  y: number;
  w: number;
  h: number;
  primary?: boolean;
}

/** The mockup's geometry (viewBox 1010 x 344): three lanes, seven nodes. */
const NODES: readonly NodeSpec[] = [
  { id: "policy", title: "Python policy", icon: "P", lane: "01 · Policy", link: "decision", x: 16, y: 54, w: 186, h: 70 },
  { id: "ipc", title: "runtime_client · IPC", icon: "⇄", lane: "01 · Policy", link: "typed", x: 16, y: 204, w: 186, h: 70 },
  { id: "runtime", title: "Rust runtime", icon: "⚙", lane: "02 · Runtime", link: null, x: 282, y: 126, w: 186, h: 78, primary: true },
  { id: "sqlite", title: "SQLite WAL store", icon: "DB", lane: "02 · Runtime", link: "write", x: 552, y: 54, w: 184, h: 68 },
  { id: "supervisor", title: "Supervisor", icon: "◉", lane: "02 · Runtime", link: "launch", x: 552, y: 168, w: 184, h: 68 },
  { id: "receipts", title: "Execution receipts", icon: "✓", lane: "03 · Evidence", link: "receipts", x: 814, y: 152, w: 180, h: 68 },
  { id: "audit", title: "Цепочка аудита", icon: "≡", lane: "03 · Evidence", link: "audit", x: 814, y: 250, w: 180, h: 66 },
];

/** Each link: its path, the position of its rate pill and the two nodes it joins. */
const EDGES: Record<Link, { d: string; x: number; y: number; from: NodeId; to: NodeId }> = {
  decision: { d: "M 109 124 L 109 204", x: 109, y: 164, from: "policy", to: "ipc" },
  typed: { d: "M 202 240 C 244 240, 240 166, 282 166", x: 242, y: 203, from: "ipc", to: "runtime" },
  write: { d: "M 468 150 C 510 150, 510 88, 552 88", x: 510, y: 114, from: "runtime", to: "sqlite" },
  launch: { d: "M 468 178 C 510 178, 510 202, 552 202", x: 510, y: 194, from: "runtime", to: "supervisor" },
  receipts: { d: "M 736 202 C 775 202, 775 186, 814 186", x: 775, y: 194, from: "supervisor", to: "receipts" },
  audit: { d: "M 375 204 C 375 284, 440 284, 814 284", x: 605, y: 284, from: "runtime", to: "audit" },
};

/** The short rate on a link: the counted events per minute, "—" when the console could not count. */
export function rateText(activity: HomeActivity | null, link: string, t: Translate): string {
  const found = activity?.links.find((item) => item.link === link);
  return found ? t("{rate}/м", { rate: String(found.events_per_minute) }) : "—";
}

/** A busier link runs faster: 0.9 s to 2.2 s a dash cycle. */
function speed(activity: HomeActivity | null, link: string): string {
  const rate = activity?.links.find((item) => item.link === link)?.events_per_minute ?? 0;
  return `${Math.max(0.9, Math.min(2.2, 3 / Math.sqrt(rate + 1))).toFixed(2)}s`;
}

/** The generation without its "generation-" prefix, so it fits a node. */
const shortGeneration = (generation: string | null | undefined) => (generation ? generation.replace(/^generation-/, "") : "—");

function cutoverText(store: StoreFacts | null, t: Translate): string | null {
  if (!store || store.authority === "none") return null;
  if (store.cutover_at) return store.cutover_at.slice(0, 16).replace("T", " ");
  return store.authority === "file-ledger" ? t("не выполнен") : null;
}

/** SMIL motion ignores CSS, so the moving dot is left out when the user asks for less motion. */
function useReducedMotion(): boolean {
  const query = typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;
  const [reduced, setReduced] = useState(query?.matches ?? false);
  useEffect(() => {
    if (!query) return;
    const update = () => setReduced(query.matches);
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, [query]);
  return reduced;
}

export function Topology({ snapshot, activity }: { snapshot: HomeSnapshot | null; activity: HomeActivity | null }) {
  const { t } = useI18n();
  const reduced = useReducedMotion();
  const [selected, setSelected] = useState<NodeId>("runtime");
  const store = snapshot?.store ?? null;
  const states = Object.fromEntries(LINKS.map((link) => [link, linkState(activity, link, t)])) as Record<Link, ReturnType<typeof linkState>>;
  const anyLive = LINKS.some((link) => states[link].animated);
  const failed = Object.fromEntries(LINKS.map((link) => [link, linkFailing(activity, link)])) as Record<Link, boolean>;
  const failing = LINKS.filter((link) => failed[link]);
  const found = (link: Link) => !!activity?.links.some((item) => item.link === link);
  const workers = snapshot?.active_workers ?? null;
  const uptime = uptimeText(snapshot?.runtime?.started_at, Date.now(), t);

  const sub: Record<NodeId, string> = {
    policy: "coordinator · approval",
    ipc: "typed request · CAS",
    runtime: `single writer · ${storeSchemaSummary(store) ?? "—"}`,
    sqlite: store?.db_schema != null ? `DB v${store.db_schema} · generation ${shortGeneration(store.generation)}` : `generation ${shortGeneration(store?.generation)}`,
    supervisor: "process · OCI · QA",
    audit: store?.audit_records != null ? t("{count} записей", { count: store.audit_records }) : t("нет данных"),
    receipts: "exit evidence · QA",
  };
  const cutover = cutoverText(store, t);
  const description: Record<NodeId, string> = {
    policy: t("Принимает решения политики, проверяет approval и формирует план верификации."),
    ipc: t("Типизированный обмен между Python-координатором и Rust runtime с проверкой ревизии."),
    runtime: store
      ? [
          t("Единственный писатель состояния (authority: {authority}), формат ledger {ledger}, схема БД {db}.", {
            authority: store.authority,
            ledger: store.schema != null ? `v${store.schema}` : "—",
            db: store.db_schema != null ? `v${store.db_schema}` : "—",
          }),
          store.reason ? t(store.reason) : "",
        ]
          .filter(Boolean)
          .join(" ")
      : t("Нет данных о runtime-store в текущем снимке."),
    sqlite: t("Хранилище транзакций в режиме WAL: generation {generation}, cutover {cutover}.", {
      generation: store?.generation ?? "—",
      cutover: cutover ?? "—",
    }),
    supervisor: [
      t("Запускает процессы и контейнеры worker и наблюдает за ними, ведёт линию QA."),
      workers === null ? "" : t("Сейчас запущено или работает dispatch: {count}.", { count: workers }),
    ]
      .filter(Boolean)
      .join(" "),
    audit: store?.audit_records != null
      ? t("Неизменяемый журнал операций runtime: {count} записей.", { count: store.audit_records })
      : t("Неизменяемый журнал операций runtime."),
    receipts: t("Квитанции завершения запусков и exit-коды для QA gate и публикации."),
  };
  /** Product names stay as they are; only the Russian audit title is translated. */
  const title = (node: NodeSpec) => (node.id === "audit" ? t(node.title) : node.title);
  const metric = (node: NodeSpec): string => {
    if (node.id === "runtime") return uptime ?? "—";
    if (node.id === "supervisor") return workers === null ? "—" : t("{count} ворк.", { count: workers });
    return node.link ? rateText(activity, node.link, t) : "—";
  };
  const nodeDot = (node: NodeSpec): string => {
    if (!node.link) {
      if (!store) return "ds-home-node-dot";
      return store.authority === "none" ? "ds-home-node-dot ds-home-node-dot-err" : "ds-home-node-dot ds-home-node-dot-ok";
    }
    if (failed[node.link]) return "ds-home-node-dot ds-home-node-dot-err";
    return states[node.link].animated ? "ds-home-node-dot ds-home-node-dot-ok" : "ds-home-node-dot";
  };
  const current = NODES.find((node) => node.id === selected)!;
  const connected = (link: Link) => EDGES[link].from === selected || EDGES[link].to === selected;
  const pick = (id: NodeId) => setSelected(id);
  const onKey = (event: KeyboardEvent<SVGGElement>, id: NodeId) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    pick(id);
  };

  const status = !activity ? (
    <span className="ds-home-pill">
      <i className="ds-dot" />
      {t("нет данных")}
    </span>
  ) : failing.length ? (
    <span className="ds-home-pill ds-home-pill-err">
      <i className="ds-dot ds-dot-err" />
      {t("сбой · {links}", { links: failing.join(", ") })}
    </span>
  ) : anyLive ? (
    <span className="ds-home-pill ds-home-pill-live">
      <i className="ds-dot ds-dot-ok ds-dot-live-pulse" />
      {t("live · {rate} соб/мин", { rate: String(activity.events_per_minute) })}
    </span>
  ) : (
    <span className="ds-home-pill">
      <i className="ds-dot" />
      {activity.last_event_age_seconds === null
        ? t("покой · нет событий в окне")
        : t("покой · событие {age}", { age: ageText(activity.last_event_age_seconds, t) })}
    </span>
  );

  return (
    <section id="home-contour" className="ds-panel ds-home-card ds-home-topo" aria-labelledby="home-topo-title">
      <div className="ds-home-head">
        <span className="ds-home-title">
          <h2 id="home-topo-title" className="ds-home-h">{t("Топология и живые потоки")}</h2>
          {status}
        </span>
        <div className="ds-home-actions">
          <span className="ds-home-pill">authority: {store?.authority ?? t("нет данных")}</span>
          <a className="ds-btn ds-btn-sm ds-btn-ghost" href={href("harness")}>
            Harness →
          </a>
        </div>
      </div>

      <div className="ds-home-stage">
        <svg className="ds-home-svg" viewBox="0 0 1010 344" preserveAspectRatio="xMidYMid meet" role="group" aria-label={t("Топология и живые потоки Harness")}>
          <desc>{t("Схема показывает устройство контура, а не поток конкретного batch. Python решает; Rust пишет состояние и исполняет.")}</desc>
          <rect className="ds-home-lane" x="6" y="8" width="206" height="328" rx="14" />
          <rect className="ds-home-lane" x="270" y="8" width="478" height="328" rx="14" />
          <rect className="ds-home-lane" x="804" y="8" width="200" height="328" rx="14" />
          <text className="ds-home-lane-label" x="18" y="29">01 · POLICY &amp; IPC</text>
          <text className="ds-home-lane-label" x="284" y="29">02 · RUNTIME &amp; EXECUTION</text>
          <text className="ds-home-lane-label" x="816" y="29">03 · EVIDENCE</text>
          {LINKS.map((link) => {
            const edge = EDGES[link];
            const live = states[link].animated;
            const err = failed[link];
            const classes = ["ds-home-edge", live ? "ds-home-edge-live" : "", err ? "ds-home-edge-err" : "", connected(link) ? "" : "ds-home-edge-dim"].filter(Boolean).join(" ");
            const spd = speed(activity, link);
            return (
              <g key={link} className={classes} data-link={link}>
                <path className="ds-home-flow" d={edge.d} />
                {err ? <path className="ds-home-flow-err" d={edge.d} /> : null}
                {live ? (
                  <>
                    <path className="ds-home-flow-live" style={{ ["--ds-home-spd" as string]: spd }} d={edge.d} />
                    {reduced ? null : (
                      <circle className="ds-home-flow-dot" r="3">
                        <animateMotion dur={spd} repeatCount="indefinite" path={edge.d} />
                      </circle>
                    )}
                  </>
                ) : null}
                <g transform={`translate(${edge.x}, ${edge.y})`}>
                  <rect className="ds-home-rate-bg" x="-30" y="-10" width="60" height="20" rx="10" />
                  <text className={`ds-home-rate${err ? " ds-home-rate-err" : live ? " ds-home-rate-live" : found(link) ? "" : " ds-home-rate-none"}`} y="3.5">
                    {rateText(activity, link, t)}
                  </text>
                </g>
              </g>
            );
          })}
          {NODES.map((node) => (
            <g
              key={node.id}
              className={["ds-home-node", node.primary ? "ds-home-node-primary" : "", selected === node.id ? "ds-home-node-on" : ""].filter(Boolean).join(" ")}
              data-node={node.id}
              transform={`translate(${node.x}, ${node.y})`}
              role="button"
              tabIndex={0}
              aria-pressed={selected === node.id}
              aria-description={node.lane}
              onClick={() => pick(node.id)}
              onKeyDown={(event) => onKey(event, node.id)}
            >
              <rect className="ds-home-node-box" width={node.w} height={node.h} rx="12" />
              <rect className="ds-home-node-icon-bg" x="10" y="10" width="24" height="24" rx="7" />
              <text className="ds-home-node-icon" x="22" y="26">{node.icon}</text>
              <text className="ds-home-node-title" x="42" y="22">{title(node)}</text>
              <circle className={nodeDot(node)} cx={node.w - 14} cy="18" r="3.5" />
              <text className="ds-home-node-sub" x="42" y="38">{sub[node.id]}</text>
              <text className="ds-home-node-metric" x={node.w - 12} y={node.h - 11}>{metric(node)}</text>
            </g>
          ))}
        </svg>
      </div>

      <div className="ds-home-inspector" id="home-inspector" aria-live="polite">
        <div>
          <b>{title(current)}</b> <span className="ds-home-inspector-lane">· {current.lane}</span> —{" "}
          <span className="ds-home-inspector-text">{description[current.id]}</span>
        </div>
        <span className="ds-home-pill">{metric(current)}</span>
      </div>

      <ul
        className="ds-home-flows"
        aria-label={t("Активность контура")}
        title={t("Счётчики по звеньям считаются по событиям, которые увидела консоль (опрос раз в секунду); точность в пределах интервала опроса.")}
      >
        {LINKS.map((link) => (
          <li
            key={link}
            data-link={link}
            className={failed[link] ? "ds-home-flow-chip ds-home-flow-chip-err" : states[link].animated ? "ds-home-flow-chip ds-home-flow-chip-live" : "ds-home-flow-chip"}
          >
            <span className="ds-home-flow-chip-top">
              <span>{link}</span>
              <i className={failed[link] ? "ds-dot ds-dot-err" : states[link].animated ? "ds-dot ds-dot-ok" : "ds-dot"} />
            </span>
            <b className={activity ? "" : "ds-muted"} title={states[link].label}>
              {linkShort(activity, link, t)}
            </b>
          </li>
        ))}
      </ul>
    </section>
  );
}
