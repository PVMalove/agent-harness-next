/* Home R1 (docs/rfc/web-console-v4.md §3), the right column: the compact «Здоровье» block with the
   Офлайн / Онлайн switch and «Контекст» with six areas. Every value is a fact of the Home snapshot
   or of the counted activity; a fact without a source reads "нет данных". */
import type { ReactNode } from "react";
import { RefreshButton } from "../ds";
import { groupLabel, useI18n } from "../i18n";
import { href } from "../navigation";
import { ageText } from "../routes/homeActivity";
import type { AreaCounters, HarnessInstall, HealthCounters, HomeActivity, HomeSnapshot } from "../ws/types";
import { healthTotal, storeSchemaSummary } from "../ws/types";

type Translate = (text: string, values?: Readonly<Record<string, string | number>>) => string;

/** The page a health area opens: its own section when the console has one, else Diagnostics. */
export function areaRoute(group: string): string {
  if (group === "skills" || group === "files") return "update-harness";
  if (group === "repo_map" || group === "repo-map") return "repo-map";
  if (group === "orchestration") return "orchestration";
  return "diagnostics";
}

/** The worst state of an area as one dot and one short count, as in the mockup. */
function areaSummary(area: AreaCounters, t: Translate): { dot: string; text: string } {
  if (area.fail) return { dot: "ds-dot-err", text: t("{count} ош.", { count: area.fail }) };
  if (area.warn) return { dot: "ds-dot-warn", text: t("{count} вним.", { count: area.warn }) };
  if (area.ok) return { dot: "ds-dot-ok", text: "ok" };
  return { dot: "", text: t("{count} проп.", { count: area.skipped }) };
}

export function HealthCard({
  health,
  areas,
  online,
  onMode,
  onRefresh,
  canRefresh,
  refreshing = false,
  checkedAt,
}: {
  health: HealthCounters | null;
  areas: AreaCounters[];
  online: boolean;
  onMode: (online: boolean) => void;
  onRefresh: () => void;
  canRefresh: boolean;
  refreshing?: boolean;
  checkedAt: Date | null;
}) {
  const { t, language } = useI18n();
  const total = health ? healthTotal(health) : 0;
  const clock = checkedAt ? new Intl.DateTimeFormat(language, { timeStyle: "medium" }).format(checkedAt) : "—";
  const share = (value: number) => `${total ? (value / total) * 100 : 0}%`;
  const label = health
    ? `${t("пройдено")}: ${health.ok}; ${t("внимание")}: ${health.warn}; ${t("ошибки")}: ${health.fail}; ${t("пропущено")}: ${health.skipped}`
    : t("нет данных");
  const count = (id: string, value: number | undefined) => <b id={id}>{value ?? "—"}</b>;
  return (
    <section id="home-health" className="ds-panel ds-home-card" aria-labelledby="home-health-title">
      <div className="ds-home-head">
        <span className="ds-home-title">
          <h2 id="home-health-title" className="ds-home-h">{t("Здоровье")}</h2>
          <span
            id="home-checked"
            className="ds-home-pill"
            title={`${clock} · ${online ? t("Онлайн · обновление только по запросу") : t("Офлайн · обновление каждые 15 секунд")}`}
          >
            {t("{count} проверок", { count: total })} · {online ? t("по запросу") : t("авто 15 с")}
          </span>
        </span>
        <div className="ds-home-actions">
          <div className="ds-home-seg" role="group" aria-label={t("Режим проверки здоровья")}>
            <button className={online ? "" : "ds-on"} type="button" aria-pressed={!online} onClick={() => onMode(false)}>
              {t("Офлайн")}
            </button>
            <button className={online ? "ds-on" : ""} type="button" aria-pressed={online} onClick={() => onMode(true)}>
              {t("Онлайн")}
            </button>
          </div>
          <RefreshButton
            id="home-refresh"
            className="ds-btn ds-btn-sm ds-btn-ghost ds-home-icon-btn"
            loading={refreshing}
            disabled={!canRefresh}
            aria-label={t("Проверить")}
            title={t("Проверить")}
            onClick={onRefresh}
          />
        </div>
      </div>

      <div className="ds-home-strip" role="img" aria-label={label}>
        {health
          ? (
              [
                ["ok", health.ok],
                ["warn", health.warn],
                ["err", health.fail],
                ["skip", health.skipped],
              ] as const
            ).map(([tone, value]) =>
              value ? <span key={tone} className={`ds-home-strip-${tone}`} style={{ width: share(value) }} /> : null,
            )
          : null}
      </div>

      <div className="ds-home-nums">
        <span>
          <i className="ds-dot ds-dot-ok" />
          {count("health-ok", health?.ok)} {t("пройдено")}
        </span>
        <span>
          <i className="ds-dot ds-dot-warn" />
          {count("health-warn", health?.warn)} {t("вним.")}
        </span>
        <span>
          <i className="ds-dot ds-dot-err" />
          {count("health-fail", health?.fail)} {t("ошибки")}
        </span>
        <span>
          <i className="ds-dot" />
          {count("health-skipped", health?.skipped)} {t("пропущ.")}
        </span>
      </div>

      <div id="home-areas" className="ds-home-areas">
        {areas.length ? (
          areas.map((area) => {
            const name = groupLabel(language, area.area);
            const summary = areaSummary(area, t);
            return (
              <a
                className="ds-home-area"
                key={area.area}
                href={href(areaRoute(area.area))}
                aria-description={`${t("пройдено")} ${area.ok}, ${t("внимание")} ${area.warn}, ${t("ошибки")} ${area.fail}, ${t("пропущено")} ${area.skipped}`}
              >
                <span title={name}>{name}</span>
                <b>
                  <i className={`ds-dot ${summary.dot}`} />
                  {summary.text}
                </b>
              </a>
            );
          })
        ) : (
          <span className="ds-home-empty">{t("нет данных")}</span>
        )}
      </div>
    </section>
  );
}

/** One fact; a fact without a source shows the explicit no-data state. */
function Fact({ label, value, tone = "" }: { label: string; value: string | null; tone?: string }) {
  const { t } = useI18n();
  return (
    <div className="ds-home-kv-row">
      <dt>{label}</dt>
      {value === null ? (
        <dd className="ds-home-no-data" title={t("Недоступно в текущем снимке")}>
          {t("нет данных")}
        </dd>
      ) : (
        <dd className={tone} title={value}>
          {value}
        </dd>
      )}
    </div>
  );
}

function Box({ title, dot, children }: { title: string; dot: string; children: ReactNode }) {
  return (
    <section className="ds-home-box">
      <h3 className="ds-home-box-head">
        <span>{title}</span>
        <i className={`ds-dot ${dot}`} />
      </h3>
      {children}
    </section>
  );
}

/** The installed capability names; a name outside the catalog is marked. */
function capabilityText(install: HarnessInstall, t: Translate): string {
  if (!install.capability_names.length) return t("не установлены");
  return install.capability_names
    .map((name) => (install.uncatalogued.includes(name) ? `${name} (${t("вне каталога")})` : name))
    .join(" · ");
}

export function ContextCard({ snapshot, activity }: { snapshot: HomeSnapshot | null; activity: HomeActivity | null }) {
  const { t, fact, language, state: stateText } = useI18n();
  const number = (value: number) => new Intl.NumberFormat(language).format(value);
  const project = snapshot?.project ?? null;
  const install = snapshot?.harness ?? null;
  const store = snapshot?.store ?? null;
  const drift = snapshot?.drift_counts ?? null;
  const map = snapshot?.repo_map.head_map ?? null;
  const stale = snapshot?.repo_map.stale_map ?? null;
  const memory = snapshot?.memory ?? null;
  const policy = memory?.policy ?? null;
  const tier = snapshot?.repo_map.tier ?? null;
  const top = snapshot?.repo_map.languages[0] ?? null;

  const harnessDot = !install ? "" : !install.installed || drift?.total || install.uncatalogued.length ? "ds-dot-warn" : "ds-dot-ok";
  const storeDot = !store ? "" : store.authority === "none" ? "ds-dot-err" : store.authority === "runtime-store" ? "ds-dot-ok" : "ds-dot-warn";
  const mapDot = !snapshot ? "" : map ? "ds-dot-ok" : stale ? "ds-dot-warn" : "";
  const memoryDot = !memory?.state ? "" : memory.state.status === "ok" ? "ds-dot-ok" : memory.state.status === "fail" ? "ds-dot-err" : "ds-dot-warn";
  const watchDot = !activity ? "" : activity.events_total_window > 0 ? "ds-dot-ok" : "";

  return (
    <section id="home-context" className="ds-panel ds-home-card ds-home-context" aria-labelledby="home-context-title">
      <div className="ds-home-head">
        <h2 id="home-context-title" className="ds-home-h">{t("Контекст")}</h2>
        <span className="ds-home-pill ds-home-pill-clip" title={project?.name ?? undefined}>
          {project?.name ?? t("нет данных")} · {t("{count} областей", { count: 6 })}
        </span>
      </div>
      <div className="ds-home-boxes" tabIndex={0} role="region" aria-label={t("Контекст")}>
        <Box title={t("Проект")} dot={project ? "ds-dot-ok" : ""}>
          <dl className="ds-home-kv">
            <Fact label={fact("Имя")} value={project?.name ?? null} />
            <Fact label={fact("Ветка")} value={project?.branch ?? null} />
            <Fact label={fact("Трекер")} value={project?.tracker || null} />
          </dl>
        </Box>
        <Box title="Harness" dot={harnessDot}>
          <dl className="ds-home-kv">
            <Fact
              label={fact("Установлено")}
              value={install ? (install.installed ? install.installed_version : t("не установлен")) : null}
            />
            <Fact label="Capability" value={install ? capabilityText(install, t) : null} />
            <Fact label={fact("Скиллы")} value={install ? `${install.skills} · drift ${drift ? drift.total : "—"}` : null} />
          </dl>
        </Box>
        <Box title="Runtime store" dot={storeDot}>
          <dl className="ds-home-kv">
            <Fact label="Authority" value={store?.authority ?? null} />
            <Fact
              label="Schema"
              value={storeSchemaSummary(store) ? `${storeSchemaSummary(store)} · ${store?.generation ?? "—"}` : null}
            />
            <Fact label="Audit" value={store?.audit_records != null ? t("{count} записей", { count: store.audit_records }) : null} />
          </dl>
        </Box>
        <Box title="Repo Map" dot={mapDot}>
          <dl className="ds-home-kv">
            <Fact label={fact("Уровень")} value={tier ? (map ? `${tier} · ${map.commit}` : tier) : null} />
            <Fact
              label={t("Файлы")}
              value={
                !map
                  ? null
                  : top
                    ? t("{files} файлов · {count} {ext}", { files: number(map.files), count: number(top.files), ext: top.ext || t("без расширения") })
                    : t("{files} файлов", { files: number(map.files) })
              }
            />
            <Fact label={t("Объём")} value={map ? t("≈{count} токенов", { count: number(map.estimated_tokens) }) : null} />
          </dl>
          {snapshot && !map && stale ? (
            <p className="ds-home-box-note">
              {t("Карта {commit} устарела для HEAD: {files} файлов, ≈{tokens} токенов", {
                commit: stale.commit.slice(0, 7),
                files: number(stale.files),
                tokens: number(stale.estimated_tokens),
              })}{" "}
              <a href={href("repo-map")}>{t("Перестроить")} →</a>
            </p>
          ) : null}
        </Box>
        <Box title={t("Память")} dot={memoryDot}>
          <dl className="ds-home-kv">
            <Fact
              label={fact("Состояние")}
              value={memory?.state ? `${stateText(memory.state.status)}: ${t(memory.state.message)}` : null}
            />
            <Fact label={t("Источники")} value={policy ? policy.source_types.join(" · ") || "—" : null} />
            <Fact
              label={t("Лимит")}
              value={
                policy && policy.top_k !== null && policy.max_tokens !== null
                  ? t("{top} · {tokens} токенов", { top: policy.top_k, tokens: number(policy.max_tokens) })
                  : null
              }
            />
          </dl>
        </Box>
        <Box title={t("Наблюдение")} dot={watchDot}>
          <dl className="ds-home-kv">
            <Fact label={t("Окно")} value={activity ? t("{count} с", { count: activity.window_seconds }) : null} />
            <Fact label={t("События")} value={activity ? String(activity.events_total_window) : null} />
            <Fact
              label={t("Последнее")}
              value={activity ? (activity.last_event_age_seconds === null ? "—" : ageText(activity.last_event_age_seconds, t)) : null}
            />
          </dl>
        </Box>
      </div>
    </section>
  );
}
