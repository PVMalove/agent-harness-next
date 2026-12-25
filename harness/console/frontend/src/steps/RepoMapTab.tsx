/* «Repo Map» of a session (v4 R6): the map that went into the Context Package of the selected
   dispatch (`context_package.map`, read only). The head names the role, the snapshot and the tier
   (with the reason of a degraded one), the seeds by source without their files, and the Repo Map
   and memory budgets. Below come the files of the map by graph step from the seeds with the reason
   each one is in, the memory pointers, and the files left out with the reason. The comparison
   with the general map of the same commit closes the head. */
import { Loading } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { EXCLUSIONS, exclusionLabel } from "../ws/contextMap";
import type { ContextMap, ExclusionReason, GraphVia, MapFile, SeedSource } from "../ws/contextMap";
import { roleName } from "./ActivityViews";

const SEEDS: Readonly<Record<SeedSource, [label: string, tone: string]>> = {
  changed: ["изменён в batch", "ds-dot-ok"],
  required: ["required_paths брифа", "ds-dot-ok"],
  preflight: ["preflight", "ds-dot-ok"],
  neighbour: ["сосед изменённого", "ds-dot-warn"],
  other: ["другой источник", "ds-dot-warn"],
  memory: ["RAG-память", ""],
};

const short = (sha: string | null) => (sha ? sha.slice(0, 8) : "—");
/** A token figure or a file count, or a dash when it is unknown. */
const amount = (value: number | null) => (value === null ? "—" : value.toLocaleString("ru-RU"));
const base = (path: string) => path.split("/").at(-1) ?? path;

/** Why a file past step 0 is in the map: its edge kind, the file one step closer and the edge's
    confidence; an edge the closer file names (imports, references) points back at it. */
export const viaText = (via: GraphVia): string =>
  `${via.kind} ${via.edge === "imports" || via.edge === "references" ? "←" : "→"} ${base(via.path)} · ${via.confidence}`;

function Budget({ label, used, max, tone }: { label: string; used: number | null; max: number | null; tone: string }) {
  const share = max && used ? Math.min(100, (used / max) * 100) : 0;
  return (
    <div className="ds-aa-rm-line">
      <span>{label}</span>
      <span className="ds-aa-track">
        <i className={tone} style={{ width: `${used ? Math.max(2, share) : 0}%` }} />
      </span>
      <b>
        {amount(used)} / {amount(max)}
      </b>
    </div>
  );
}

export function RepoMapTab({ map, error }: { map: ContextMap | null; error: string | null }) {
  const { t } = useI18n();
  if (error && !map) {
    return (
      <div className="ds-aa-empty" id="work-repomap" data-code={error}>
        {error === "not_found" ? t("Context Package этой сессии не записан или собран без Repo Map.") : t("Repo Map не получена: {code}", { code: error })}
      </div>
    );
  }
  if (!map) return <Loading />;
  const seeds = Object.entries(map.seeds) as [SeedSource, number][];
  const seedTotal = seeds.filter(([source]) => source !== "memory").reduce((total, [, count]) => total + count, 0);
  const steps = map.steps.filter((step) => step.step >= 0).sort((a, b) => a.step - b.step);
  const unreachable = map.steps.filter((step) => step.step < 0).flatMap((step) => step.files);
  const reason = (file: MapFile) =>
    file.seed ? `seed · ${t(SEEDS[file.seed][0])}${file.reason ? ` · ${file.reason}` : ""}` : file.via ? viaText(file.via) : file.reason ?? "";
  const stepTitle = (step: number) => (step === 0 ? t("Seeds · шаг 0") : step === 1 ? t("1 шаг по графу") : t("{count} шага по графу", { count: step }));
  const depth = map.budgets.symbol_graph_depth;
  const excludedWhy = (reason: ExclusionReason) =>
    reason === "no-path" && depth !== null ? `${t(exclusionLabel(reason))} (${t("глубина {depth}", { depth })})` : t(exclusionLabel(reason));
  const cut: { path: string; why: string }[] = [
    ...map.excluded.map((item) => ({ path: item.path, why: excludedWhy(item.reason) })),
    ...unreachable.map((file) => ({ path: file.path, why: t("нет пути от seeds") })),
    ...map.outside.map((item) => ({ path: item.path, why: `${t("дальше глубины графа")} · ${viaText(item.via)}` })),
  ];
  const general = map.general;
  let number = 0;
  return (
    <div className="ds-aa-rm" id="work-repomap" data-scroll="list" tabIndex={0} role="region" aria-label="Repo Map">
      <div className="ds-aa-rm-head">
        <span className="ds-aa-rm-head-l">
          <span>
            {t("Context Package роли")} <b>{map.role ? roleName(map.role) : "—"}</b>
          </span>
          <code>snapshot {short(map.candidate_commit)}</code>
          <span className="ds-aa-pill" data-tier={map.tier ?? ""}>
            <i className={`ds-dot ${map.tier === "full" ? "ds-dot-ok" : "ds-dot-warn"}`} />
            tier: {map.tier ?? "—"}
          </span>
        </span>
        <span className="ds-aa-rm-seeds" id="work-repomap-seeds">
          <b>{t("Seeds: {count}", { count: seedTotal })}</b>
          {seeds.map(([source, count]) => (
            <span key={source} data-seed={source}>
              <i className={`ds-dot ${SEEDS[source]?.[1] ?? ""}`} />
              {t(SEEDS[source]?.[0] ?? source)} · {count}
            </span>
          ))}
        </span>
      </div>
      {map.tier !== "full" && map.degradation_reason ? (
        <div className="ds-aa-banner">
          <i className="ds-dot ds-dot-warn" />
          <span>{map.degradation_reason}</span>
        </div>
      ) : null}
      <div className="ds-aa-rm-budget">
        <Budget label="Repo Map" used={map.budgets.repo_map_tokens} max={map.budgets.repo_map_max_tokens} tone="ds-aa-fill-ok" />
        <Budget label="symbol_graph" used={map.budgets.map_tokens} max={map.budgets.package_max_tokens} tone="ds-aa-fill-ok" />
        <Budget label="RAG" used={map.budgets.memory_tokens} max={map.budgets.memory_max_tokens} tone="ds-aa-fill-warn" />
      </div>
      {general ? (
        <div className="ds-aa-banner" id="work-repomap-general">
          <i className="ds-dot" />
          <span>
            {t("Против общей карты {commit}: {both} общих файлов, {task} только в карте задачи, {general} только в общей; общая — {tokens} токенов.", {
              commit: short(general.commit),
              both: general.both,
              task: general.task_only,
              general: general.general_only,
              tokens: amount(general.tokens),
            })}
          </span>
        </div>
      ) : null}
      <div className="ds-aa-rm-list">
        {steps.map((step) => (
          <div className="ds-aa-rm-group" key={step.step} data-step={step.step}>
            <div className="ds-aa-rm-grp">
              <span>{stepTitle(step.step)}</span>
              <span>{step.files.length}</span>
            </div>
            {step.files.map((file) => (
              <div className="ds-aa-rm-row" key={file.path} data-path={file.path}>
                <span className="ds-aa-rm-no">{++number}</span>
                <span className="ds-aa-path" title={file.path}>
                  {file.path}
                </span>
                {typeof file.utility_score === "number" && (
                  <span className="ds-aa-pill" data-utility-score={file.utility_score}>
                    {file.utility_score}/10
                  </span>
                )}
                <span className="ds-aa-rm-why" title={reason(file)}>
                  {reason(file)}
                </span>
              </div>
            ))}
          </div>
        ))}
        {map.memory.pointers.length ? (
          <div className="ds-aa-rm-group" data-step="memory">
            <div className="ds-aa-rm-grp">
              <span>{t("RAG-память")}</span>
              <span>{map.memory.pointers.length}</span>
            </div>
            {map.memory.pointers.map((pointer, index) => {
              const path = typeof pointer.path === "string" ? pointer.path : "—";
              const why = [pointer.title, pointer.inclusion_reason].filter((item): item is string => typeof item === "string" && item !== "").join(" · ");
              return (
                <div className="ds-aa-rm-row" key={`${path}-${index}`} data-path={path}>
                  <span className="ds-aa-rm-no">·</span>
                  <span className="ds-aa-path" title={path}>
                    {path}
                  </span>
                  <span className="ds-aa-rm-why" title={why}>
                    {why}
                  </span>
                </div>
              );
            })}
          </div>
        ) : null}
        {map.selection ? (
          <span className="ds-aa-note" id="work-repomap-reasons">
            {EXCLUSIONS.map(([, label, key]) => `${t(label)}: ${amount(map.selection![key])}`).join(" · ")}
          </span>
        ) : null}
        {cut.length ? (
          <div className="ds-aa-rm-group" data-step="cut">
            <div className="ds-aa-rm-grp">
              <span>{t("Не вошли в карту")}</span>
              <span>{cut.length}</span>
            </div>
            {cut.map((item, index) => (
              <div className="ds-aa-rm-row ds-aa-rm-cut" key={`${item.path}-${index}`} data-path={item.path}>
                <span className="ds-aa-rm-no">—</span>
                <span className="ds-aa-path" title={item.path}>
                  {item.path}
                </span>
                <span className="ds-aa-rm-why" title={item.why}>
                  {item.why}
                </span>
              </div>
            ))}
            {map.selection?.excluded_truncated || map.outside_truncated ? <span className="ds-aa-note">{t("Список исключённых файлов усечён.")}</span> : null}
          </div>
        ) : null}
      </div>
      <div className="ds-aa-foot ds-aa-rm-foot">
        <span>
          {t("Карта закреплена в brief при")} <code>dispatch create</code>, {t("только чтение. Файлы без пути от seeds в карту не входят.")}
        </span>
        <a className="ds-btn ds-btn-sm" href={href("repo-map")} id="work-open-repomap">
          {t("Открыть в Repo Map →")}
        </a>
      </div>
    </div>
  );
}

/** The files of the map: every file of a step from the seeds on. */
export const mapFiles = (map: ContextMap): number => map.steps.filter((step) => step.step >= 0).reduce((total, step) => total + step.files.length, 0);
