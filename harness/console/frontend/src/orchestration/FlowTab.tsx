/* «Поток и качество» of the v4 Orchestration mockup: the edge-to-edge pipeline scheme «Живой поток
   конвейера» (1280×278, three zones, the forward flow and the returns into Developer on separate
   corridors) that takes the free height (RFC R7: `flex: 1`), the node inspector, and three compact
   telemetry islands (`flex: none`). A node counts the ledger's open stages of its role or the
   kernel's analytics figure; only a live step and a recorded return move. */
import { useState } from "react";
import type { KeyboardEvent } from "react";
import { useI18n } from "../i18n";
import { roleName } from "../steps/ActivityViews";
import { shortDispatch } from "../dispatchId";
import type { EvidenceCell, EvidenceRow, OrchestrationSnapshot } from "../ws/ledger";
import { liveSteps, seconds } from "./format";
import { ACTIVE, ATTENTION, countsOf, numberOf, sum } from "./model";
import type { DotTone } from "./model";
import { Dot, Island, KvGrid, ScrollList } from "./ui";

type NodeId =
  | "approve_plan"
  | "arch"
  | "dev"
  | "verify"
  | "review"
  | "qa"
  | "ver_ret"
  | "rev_find"
  | "qa_find"
  | "approve_qa"
  | "report"
  | "publish"
  | "pr";

interface TopoNode {
  title: string;
  sub: string;
  zone: string;
  /** What the node stands for, then the facts behind its count. */
  desc: string;
  count: number;
  live: boolean;
  gate: boolean;
  ret: boolean;
}

const ROLE_SETS: Readonly<Record<string, readonly string[]>> = {
  arch: ["architect"],
  dev: ["developer", "conflict-resolver", "rebaser"],
  verify: ["verification"],
  review: ["review", "code-review"],
  qa: ["qa"],
};
/** The live-step node names of format.ts `liveSteps` per scheme node. */
const LIVE_NODE: Readonly<Record<string, string>> = {
  arch: "Архитектор",
  dev: "Разработчик",
  review: "Code review",
  qa: "QA · clean-room",
  approve_qa: "Approve QA",
  report: "Итоговый отчёт",
};

function useNodes(data: OrchestrationSnapshot, ticket: string): Record<NodeId, TopoNode> {
  const { t } = useI18n();
  const stages = ticket ? data.ledger.stages.filter((stage) => stage.ticket === ticket) : data.ledger.stages;
  const batches = ticket ? data.ledger.batches.filter((batch) => batch.ticket === ticket) : data.ledger.batches;
  const live = liveSteps({ ...data.ledger, stages, batches });
  const liveNodes = new Set(live.map((step) => step.node));
  const quality = data.analytics.quality;
  const gates = data.analytics.gates;
  const returns = countsOf(quality.returns_by_role);
  const findings = countsOf(quality.findings_by_severity);
  const prStates = countsOf(gates.pr_states);
  const open = (key: string) => stages.filter((stage) => ROLE_SETS[key]!.includes(stage.role) && (ACTIVE.has(stage.state) || ATTENTION.has(stage.state)));
  const openText = (key: string) => {
    const found = open(key);
    return found.length ? ` ${t("Открыто")}: ${found.map((stage) => stage.ticket || stage.batch_id).join(", ")}.` : ` ${t("Открытых этапов нет.")}`;
  };
  const role = (key: string, title: string, sub: string, zone: string, desc: string): TopoNode => {
    const found = open(key);
    const chip = found.length ? `${found.at(-1)!.ticket} · ` : "";
    return { title, sub: `${chip}${sub}`, zone, desc: `${desc}${openText(key)}`, count: found.length, live: LIVE_NODE[key] ? liveNodes.has(LIVE_NODE[key]!) : false, gate: false, ret: false };
  };
  const gateCount = (name: string) => live.filter((step) => step.node === name).length;
  const awaitingPlan = ticket ? batches.filter((batch) => batch.state === "awaiting-approval" || batch.state === "awaiting_approval").length : (numberOf(gates.awaiting) ?? 0);
  const ret = (count: number, title: string, sub: string, desc: string): TopoNode => ({ title, sub, zone: t("02 · ВОЗВРАТ"), desc, count, live: false, gate: false, ret: true });
  const reviewReturns = (returns.review ?? 0) + (returns["code-review"] ?? 0);
  const findingText = Object.entries(findings).map(([severity, count]) => `${severity} ${count}`).join(", ");
  const approveQa = gateCount("Approve QA");
  const report = gateCount("Итоговый отчёт");
  const ready = data.ledger.publish.filter((entry) => entry.verdict === "ready").length;
  const plan = t("01 · ПЛАН");
  const build = t("02 · СБОРКА");
  const evidence = t("03 · EVIDENCE");
  return {
    approve_plan: { title: t("Approve плана"), sub: t("гейт человека"), zone: plan, desc: t("План batch ждёт одобрения человека перед запуском dispatch. Ждут: {count}.", { count: awaitingPlan }), count: awaitingPlan, live: awaitingPlan > 0, gate: true, ret: false },
    arch: role("arch", t("Архитектор"), t("разбор задачи"), plan, t("При retry перезапускается сам Architect.")),
    dev: role("dev", t("Разработчик"), t("контекст + TDD"), build, t("Принимает возвраты developer-retry от Verification, Code review, QA и Публикации.")),
    verify: role("verify", "Verification", t("проверка кандидата"), build, t("Операционная проверка кандидата; при code_test-сбое возвращает в Разработчика.")),
    review: role("review", "Code review", t("свежесть базы"), build, t("Проверяет код и базу; при находках возвращает в Разработчика через Находки review.")),
    qa: role("qa", "QA · clean-room", t("закреплённый SHA"), build, t("Read-only прогон на принятом SHA; при дефекте возвращает в Разработчика через Находки QA.")),
    ver_ret: ret(returns.verification ?? 0, t("Сбой Verification"), t("code_test → Developer"), t("Возврат developer-retry из Verification при дефекте кода или тестов. Возвратов: {count}.", { count: returns.verification ?? 0 })),
    rev_find: ret(reviewReturns, t("Находки review"), t("возврат в Developer"), `${t("Возврат developer-retry в Разработчика по замечаниям review. Возвратов: {count}.", { count: reviewReturns })}${findingText ? ` ${t("Находки")}: ${findingText}.` : ""}`),
    qa_find: ret(returns.qa ?? 0, t("Находки QA"), t("дефект → Developer"), t("Возврат QA на доработку (developer-retry) или эскалация в Итоговый отчёт. Возвратов: {count}.", { count: returns.qa ?? 0 })),
    approve_qa: { title: "Approve QA", sub: t("гейт человека"), zone: evidence, desc: t("Batch прошёл QA-отчёт и ждёт решения на гейте. Ждут: {count}.", { count: approveQa }), count: approveQa, live: approveQa > 0, gate: true, ret: false },
    report: { title: t("Итоговый отчёт"), sub: t("evidence + решение"), zone: evidence, desc: t("Фиксирует evidence, вердикт гейта и принятый SHA. Ждут: {count}.", { count: report }), count: report, live: report > 0, gate: false, ret: false },
    publish: { title: t("Публикация"), sub: t("SHA · возврат при правке"), zone: evidence, desc: t("Публикует принятый SHA; кандидат, который требует правки, возвращается в Разработчика. Готовы к публикации: {count}.", { count: ready }), count: ready, live: false, gate: false, ret: false },
    pr: { title: "/to-pull-requests", sub: t("передача человеку"), zone: evidence, desc: t("PR найдено: {found}, без PR: {missing}.", { found: prStates.found ?? 0, missing: prStates.missing ?? 0 }), count: prStates.found ?? 0, live: false, gate: true, ret: false },
  };
}

const PLACES: readonly [NodeId, number, number, number][] = [
  ["approve_plan", 18, 58, 214],
  ["arch", 18, 158, 214],
  ["dev", 292, 46, 220],
  ["verify", 292, 102, 220],
  ["review", 292, 158, 220],
  ["qa", 292, 214, 220],
  ["ver_ret", 576, 102, 244],
  ["rev_find", 576, 158, 244],
  ["qa_find", 576, 214, 244],
  ["approve_qa", 980, 46, 256],
  ["report", 980, 102, 256],
  ["publish", 980, 158, 256],
  ["pr", 980, 214, 256],
];

function Topology({ nodes, selected, onSelect }: { nodes: Record<NodeId, TopoNode>; selected: NodeId; onSelect: (id: NodeId) => void }) {
  const { t } = useI18n();
  const liveInto = (id: NodeId) => nodes[id].live;
  // A return route moves only while the Developer it leads back to is at work, as in the mockup;
  // a route that never carried a return stays still.
  const returning = (count: number) => nodes.dev.live && count > 0;
  const anyReturn = returning(nodes.ver_ret.count + nodes.rev_find.count + nodes.qa_find.count);
  const flow = (d: string, on: boolean, speed: string, idle = true) => (
    <>
      {idle && <path className="ds-orch-flow-base" d={d} markerEnd="url(#ds-orch-arr-idle)" />}
      {on && <path className="ds-orch-flow-live" style={{ animationDuration: speed }} d={d} markerEnd="url(#ds-orch-arr-ok)" />}
    </>
  );
  const back = (d: string, on: boolean, arrow = true) => (
    <path className={on ? "ds-orch-flow-ret ds-orch-flow-ret-active" : "ds-orch-flow-ret"} d={d} markerEnd={arrow ? "url(#ds-orch-arr-ret)" : undefined} />
  );
  const key = (id: NodeId) => (event: KeyboardEvent<SVGGElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(id);
    }
  };
  return (
    <div className="ds-orch-topo">
      <svg className="ds-orch-topo-svg" viewBox="0 0 1280 278" preserveAspectRatio="xMidYMid meet" role="group" aria-label={t("Схема конвейера и возвратов в Разработчика")}>
        <defs>
          {(
            [
              ["idle", "ds-orch-mark-idle"],
              ["ok", "ds-orch-mark-ok"],
              ["ret", "ds-orch-mark-ret"],
            ] as const
          ).map(([id, className]) => (
            <marker key={id} id={`ds-orch-arr-${id}`} viewBox="0 0 8 7" refX="6.2" refY="3.5" markerWidth="6" markerHeight="6" orient="auto">
              <path d="M0 0.7 7 3.5 0 6.3z" className={className} />
            </marker>
          ))}
        </defs>
        <rect className="ds-orch-lane" x="6" y="6" width="238" height="256" rx="14" />
        <rect className="ds-orch-lane" x="278" y="6" width="626" height="256" rx="14" />
        <rect className="ds-orch-lane" x="966" y="6" width="308" height="256" rx="14" />
        <text className="ds-orch-lane-label" x="18" y="21">
          {t("01 · ПЛАН И APPROVE")}
        </text>
        <text className="ds-orch-lane-label" x="292" y="21">
          {t("02 · СБОРКА И ВОЗВРАТЫ В DEVELOPER")}
        </text>
        <text className="ds-orch-lane-label" x="980" y="21">
          {t("03 · EVIDENCE И ПУБЛИКАЦИЯ")}
        </text>

        {flow("M 125 98 L 125 156", liveInto("arch"), "1.25s")}
        {flow("M 232 178 L 253 178 Q 261 178 261 170 L 261 74 Q 261 66 269 66 L 290 66", liveInto("dev"), "1.2s")}
        {flow("M 402 86 L 402 100", liveInto("verify"), "1.1s")}
        {flow("M 402 142 L 402 156", liveInto("review"), "1.3s")}
        {flow("M 402 198 L 402 212", liveInto("qa"), "1.4s")}
        {flow("M 402 254 L 402 262 Q 402 270 410 270 L 916 270 Q 924 270 924 262 L 924 74 Q 924 66 932 66 L 978 66", liveInto("approve_qa"), "1.35s")}
        {flow("M 1108 86 L 1108 100", liveInto("report"), "1.45s")}
        {flow("M 1108 142 L 1108 156", false, "1.45s")}
        {flow("M 1108 198 L 1108 212", false, "1.45s")}

        {back("M 512 122 L 574 122", returning(nodes.ver_ret.count))}
        {back("M 512 178 L 574 178", returning(nodes.rev_find.count))}
        {back("M 512 234 L 574 234", returning(nodes.qa_find.count))}
        {back("M 820 226 L 854 226 Q 862 226 862 218 L 862 74 Q 862 66 854 66 L 514 66", anyReturn)}
        {back("M 820 178 L 852 178 Q 862 178 862 168", returning(nodes.rev_find.count), false)}
        {back("M 820 122 L 852 122 Q 862 122 862 112", returning(nodes.ver_ret.count), false)}
        <line className="ds-orch-flow-bridge" x1="917" y1="242" x2="931" y2="242" />
        {back("M 820 242 L 940 242 Q 948 242 948 234 L 948 130 Q 948 122 956 122 L 978 122", false)}
        {back("M 1236 178 L 1248 178 Q 1256 178 1256 170 L 1256 41 Q 1256 33 1248 33 L 464 33 Q 456 33 456 39 L 456 44", false)}

        <g className="ds-orch-tag">
          <rect x="624" y="25" width="148" height="16" rx="8" />
          <text x="698" y="36" textAnchor="middle">
            {t("← возврат с публикации")}
          </text>
        </g>
        <g className={anyReturn ? "ds-orch-tag ds-orch-tag-active" : "ds-orch-tag"}>
          <rect x="618" y="57" width="160" height="18" rx="9" />
          <text x="698" y="69" textAnchor="middle">
            {t("← возврат в Developer")}
          </text>
        </g>

        {PLACES.map(([id, x, y, w]) => {
          const node = nodes[id];
          const dot = node.live ? (node.gate ? "warn" : "live") : node.ret && node.count > 0 ? "warn" : "idle";
          const classes = ["ds-orch-node", node.live ? "ds-orch-node-live" : "", node.gate ? "ds-orch-node-gate" : "", node.ret ? "ds-orch-node-ret" : "", id === selected ? "ds-orch-node-on" : ""].filter(Boolean).join(" ");
          return (
            <g
              key={id}
              className={classes}
              data-node={id}
              role="button"
              tabIndex={0}
              aria-pressed={id === selected}
              onClick={() => onSelect(id)}
              onKeyDown={key(id)}
            >
              <rect className="ds-orch-node-bg" x={x} y={y} width={w} height={40} rx="10" />
              <circle cx={x + 14} cy={y + 15} r="3.4" className={`ds-orch-node-dot ds-orch-fill-${dot}`} />
              <text className="ds-orch-node-title" x={x + 24} y={y + 18.5}>
                {node.title}
              </text>
              <text className="ds-orch-node-sub" x={x + 14} y={y + 32}>
                {node.sub}
              </text>
              <rect className="ds-orch-node-count-bg" x={x + w - 27} y={y + 6.5} width="19" height="19" rx="9.5" />
              <text className="ds-orch-node-count" x={x + w - 17.5} y={y + 19.5}>
                {node.count}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const minutes = (value: number) => Math.round(value / 60);
const ORDER = ["architect", "developer", "review", "code-review", "qa", "verification"];
const rank = (role: string) => (ORDER.includes(role) ? ORDER.indexOf(role) : ORDER.length);

const CELL_TONE: Readonly<Record<EvidenceCell, DotTone>> = { present: "ok", stale: "warn", missing: "idle", none: "idle" };
const CELL_WORD: Readonly<Record<EvidenceCell, string>> = { present: "есть", stale: "устарело", missing: "нет", none: "нет источника" };
const EVIDENCE: readonly [keyof EvidenceRow, string][] = [
  ["developer", "Dev"],
  ["review", "Rev"],
  ["qa", "QA"],
  ["qa_run", "Run"],
  ["receipt", "Rec"],
  ["publish", "Pub"],
];

function Telemetry({ data }: { data: OrchestrationSnapshot }) {
  const { t, language, state: stateText } = useI18n();
  const flow = data.analytics.flow;
  const quality = data.analytics.quality;
  const runtime = data.analytics.runtime;
  const kpi = data.kpi;
  const stage = countsOf(flow.stage_p50_by_role);
  const wait = countsOf(flow.wait_p50_by_role);
  // The pipeline roles first, in their order; any other role after them.
  const roles = [...new Set([...Object.keys(stage), ...Object.keys(wait)])].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  const scale = Math.max(1, ...roles.map((role) => (stage[role] ?? 0) + (wait[role] ?? 0)));
  const aging = countsOf(flow.aging);
  const agingByRole = countsOf(flow.aging_by_role);
  const perDay = Array.isArray(flow.pr_per_day) ? flow.pr_per_day.map((value) => value ?? 0) : [];
  const prTotal = perDay.reduce((total, value) => total + value, 0);
  const prMax = Math.max(1, ...perDay);
  const day = new Intl.DateTimeFormat(language, { weekday: "short" });
  const outcomes = countsOf(quality.outcomes);
  const outcomeTotal = sum(outcomes);
  const failed = (outcomes.failed ?? 0) + (outcomes.blocked ?? 0);
  const findings = countsOf(quality.findings_by_severity);
  const rework = countsOf(quality.rework_by_role);
  const attempt = data.ledger.qa_attempts.at(-1);
  const bucket = (key: string) => ({ lt_15m: "< 15 мин", m15_60: "15–60 мин", h1_4: "1–4 ч", gt_4h: "> 4 ч" })[key] ?? key;
  const efficiency = numberOf(kpi.flow_efficiency_pct);
  return (
    <div className="ds-orch-tri">
      <Island title={t("Цикл и ожидание (p50)")} meta={<span className="ds-orch-legend"><i className="ds-orch-sw ds-orch-sw-stage" />{t("этап")} <i className="ds-orch-sw ds-orch-sw-wait" />{t("ожидание")}</span>} id="orch-cycle" className="ds-orch-compact">
        <ScrollList label={t("Цикл и ожидание по ролям")} className="ds-orch-bullet-list">
        <div className="ds-orch-bullets" id="orch-cycle-roles">
          {roles.length === 0 ? (
            <p className="ds-orch-note">{t("в ledger нет данных")}</p>
          ) : (
            roles.map((role) => (
              <div className="ds-orch-bullet" key={role}>
                <div className="ds-orch-bullet-head">
                  <b>{roleName(role)}</b>
                  <span className="ds-orch-mono ds-orch-faint">
                    <b className="ds-orch-ink">{t("{count} мин", { count: minutes(stage[role] ?? 0) })}</b> + {t("{count} мин", { count: minutes(wait[role] ?? 0) })}
                  </span>
                </div>
                <div className="ds-orch-track">
                  <span className="ds-orch-track-stage" style={{ width: `${((stage[role] ?? 0) / scale) * 100}%` }} />
                  <span className="ds-orch-track-wait" style={{ left: `${((stage[role] ?? 0) / scale) * 100}%`, width: `${((wait[role] ?? 0) / scale) * 100}%` }} />
                </div>
              </div>
            ))
          )}
        </div>
        </ScrollList>
        <KvGrid
          items={[
            [t("Cycle p50 / p95"), `${seconds(flow.cycle_p50_seconds, language)} / ${seconds(flow.cycle_p95_seconds, language)}`],
            [t("Эффективность"), `${efficiency === null ? "—" : `${efficiency}%`} · ${t("{count} PR/7д", { count: numberOf(kpi.throughput_7d) ?? prTotal })}`],
          ]}
        />
      </Island>

      <Island title={t("Старение и PR за 7 дн")} meta={<span className="ds-orch-mono">{t("{count} открытых", { count: numberOf(runtime.unfinished) ?? 0 })}</span>} id="orch-aging" className="ds-orch-compact">
        <KvGrid
          items={[
            [t("Младше 1 дня"), t("{count} batch", { count: aging.lt_1d ?? 0 })],
            [t("Старше 1 дня"), t("{count} batch", { count: (aging.d1_3 ?? 0) + (aging.d3_7 ?? 0) + (aging.gt_7d ?? 0) })],
            ...Object.entries(agingByRole)
              .slice(0, 2)
              .map(([name, count]) => {
                const [role, span] = name.split(":");
                return [`${roleName(role ?? "")} ${t(bucket(span ?? ""))}`, t("{count} открытых", { count })] as const;
              }),
          ]}
        />
        <div className="ds-orch-prs">
          <span className="ds-orch-label">{t("PR в день (7 дней · итого {count})", { count: prTotal })}</span>
          <div className="ds-orch-pr-bars" role="img" aria-label={perDay.join(", ")}>
            {perDay.map((value, index) => (
              <div className="ds-orch-pr-col" key={index}>
                <i className={value ? "ds-orch-pr-on" : undefined} style={{ height: value ? `${Math.max(6, (value / prMax) * 18)}px` : "4px" }} />
                <span>{day.format(new Date(Date.now() - (perDay.length - 1 - index) * 86_400_000))}</span>
              </div>
            ))}
          </div>
        </div>
      </Island>

      <Island title={t("Качество и Evidence")} meta={<span className="ds-orch-mono">{t("{ok} ок · {failed} сбой", { ok: outcomes.completed ?? 0, failed })}</span>} id="orch-quality" className="ds-orch-compact">
        <div className="ds-orch-stack" aria-hidden="true">
          {outcomeTotal > 0 &&
            Object.entries(outcomes).map(([key, value]) => (
              <span key={key} className={key === "completed" ? "ds-orch-fill-ok" : key === "failed" || key === "blocked" ? "ds-orch-fill-err" : "ds-orch-fill-idle"} style={{ width: `${(value / outcomeTotal) * 100}%` }} title={`${stateText(key)}: ${value}`} />
            ))}
        </div>
        <div className="ds-orch-quality-line">
          <span>
            Review: <b>{Object.entries(findings).map(([severity, count]) => `${stateText(severity)} ${count}`).join(" · ") || "—"}</b>
          </span>
          <span>
            Retry: <b>{Object.entries(rework).map(([role, count]) => `${roleName(role)} ${count}`).join(" · ") || "—"}</b>
          </span>
          <span className="ds-orch-push">
            {t("QA с первого раза")}: <b>{numberOf(quality.qa_first_pass) ?? 0}/{numberOf(quality.qa_tickets) ?? 0}</b>
          </span>
        </div>
        <ScrollList label={t("Матрица evidence по batch")} className="ds-orch-evidence">
          <table className="ds-orch-matrix" id="orch-evidence">
            <thead>
              <tr>
                <th scope="col">Batch</th>
                {EVIDENCE.map(([key, label]) => (
                  <th scope="col" key={key}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.ledger.evidence.map((row) => (
                <tr key={row.batch_id} data-batch={row.batch_id}>
                  <th scope="row">{row.ticket || row.batch_id}</th>
                  {EVIDENCE.map(([key]) => {
                    const cell = row[key] as EvidenceCell;
                    return (
                      <td key={key} data-cell={cell}>
                        <Dot tone={CELL_TONE[cell]} label={t(CELL_WORD[cell])} />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollList>
        <div className="ds-orch-box ds-orch-clip" id="orch-qa-attempts" title={attempt ? `${attempt.stage} · ${attempt.message}` : undefined}>
          <b>Local QA:</b>{" "}
          {attempt ? (
            <>
              <code title={attempt.dispatch_id}>{shortDispatch(attempt.dispatch_id)}</code> · {attempt.stage} · <span className="ds-muted">{attempt.message}</span>
            </>
          ) : (
            <span className="ds-muted">{t("Неудачных попыток QA нет")}</span>
          )}
        </div>
      </Island>
    </div>
  );
}

export function FlowTab({ data }: { data: OrchestrationSnapshot }) {
  const { t } = useI18n();
  const [ticket, setTicket] = useState("");
  const [selected, setSelected] = useState<NodeId>("dev");
  const nodes = useNodes(data, ticket);
  const node = nodes[selected];
  const live = liveSteps(data.ledger);
  const steps = new Map(live.map((step) => [step.ticket, step]));
  return (
    <>
      <Island
        title={t("Живой поток конвейера")}
        head={
          <span className="ds-orch-legend" aria-label={t("Обозначения маршрутов")}>
            <span>
              <i className="ds-orch-sw ds-orch-sw-fwd" />
              {t("прямой поток")}
            </span>
            <span>
              <i className="ds-orch-sw ds-orch-sw-ret" />
              {t("возврат / эскалация")}
            </span>
          </span>
        }
        meta={
          <select className="ds-select ds-orch-select" aria-label={t("Выбрать задачу")} value={ticket} onChange={(event) => setTicket(event.target.value)}>
            <option value="">{t("Все задачи ({count} в работе)", { count: live.length })}</option>
            {[...steps.values()].map((step) => (
              <option key={step.ticket} value={step.ticket}>
                {`${step.ticket} · ${step.kind === "role" ? roleName(step.role) : step.node === "Approve QA" ? "Approve QA" : t(step.node)}`}
              </option>
            ))}
          </select>
        }
        id="orch-scheme"
        className="ds-orch-flow"
      >
        <Topology nodes={nodes} selected={selected} onSelect={setSelected} />
        <div className="ds-orch-inspector" id="orch-node-inspector" aria-live="polite">
          <div>
            <b>{node.title}</b> <span className="ds-orch-faint ds-orch-mono ds-orch-small">· {node.zone}</span> — <span className="ds-muted">{node.desc}</span>
          </div>
          <span className="ds-orch-pill">{t("{count} в узле", { count: node.count })}</span>
        </div>
        <span className="ds-sr" id="orch-map-facts">
          {live.length ? `${t("живой шаг")}: ${live.map((step) => `${step.ticket} · ${step.kind === "role" ? roleName(step.role) : step.node}`).join("; ")}` : t("живого шага нет")}
        </span>
      </Island>
      <Telemetry data={data} />
    </>
  );
}
