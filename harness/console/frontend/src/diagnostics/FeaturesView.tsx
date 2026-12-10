/* The Features tab of Diagnostics (features.snapshot), design v4 R2: a master-detail split. The
   list island holds the search, the category select, the state filter pills and the features
   grouped by category; the detail island shows the selected feature at once: readiness,
   configuration with its sources, links, and the switch plan only for a feature with a boolean
   configuration key. A switch is enabled only for such a feature and while no configuration write
   is pending; the page decides what a switch does. */
import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Switch } from "../ds";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { JsonCode } from "../configuration/bits";
import { jsonLines } from "../configuration/model";
import { FEATURE_CATEGORIES, FEATURE_STATES, countsAfterToggle, stateCounts } from "../ws/features";
import type { Feature, FeatureCategory, FeatureState, FeaturesSnapshot } from "../ws/features";
import { STATE_WORD } from "./togglePlan";

/** A setting value the server sent as compact JSON text: the parsed object or list, else undefined
    (a plain value such as `true` or `60` stays a one-line text). */
function parsedJson(value: string): object | undefined {
  if (!/^\s*[[{]/.test(value)) return undefined;
  try {
    const parsed: unknown = JSON.parse(value);
    return typeof parsed === "object" && parsed !== null ? parsed : undefined;
  } catch {
    return undefined;
  }
}

/** The dot of a feature state (v4 «5% Точки»): a switched off feature is the idle grey dot. */
export const STATE_DOT: Readonly<Record<FeatureState, string>> = {
  working: "ds-dot ds-dot-ok",
  partial: "ds-dot ds-dot-warn",
  not_working: "ds-dot ds-dot-err",
  disabled: "ds-dot",
};
const LEVEL_DOT: Readonly<Record<"ok" | "warn" | "err", string>> = { ok: "ds-dot ds-dot-ok", warn: "ds-dot ds-dot-warn", err: "ds-dot ds-dot-err" };
const LEVEL_WORD: Readonly<Record<"ok" | "warn" | "err", string>> = { ok: "Выполнено", warn: "Внимание", err: "Ошибка" };
const STATE_LABEL = STATE_WORD;
const FILTER_LABEL: Readonly<Record<FeatureState, string>> = {
  working: "Работают",
  partial: "Частично",
  not_working: "Не работают",
  disabled: "Выключены",
};
export const CATEGORY_LABEL: Readonly<Record<FeatureCategory, string>> = {
  execution: "Исполнение",
  roles: "Роли",
  hooks: "Хуки",
  context: "Контекст",
  process: "Процесс",
  publication: "Публикация",
  capabilities: "Capabilities",
  platform: "Платформа",
};
const SOURCE_KIND: Readonly<Record<string, string>> = {
  capabilities: "каталог capabilities",
  hook: "хук",
  agent: "агент",
  "project.json": "project.json",
  "orchestration.json": "orchestration.json",
  "harness.lock": "harness.lock",
  runtime: "runtime",
};
export const NO_KEY_REASON = "Нет булевого ключа конфигурации для переключения";
export const PENDING_REASON = "Есть незавершённая запись конфигурации";

/** Why the switch of `feature` is disabled, or null when it can be used. */
export function switchBlocked(snapshot: FeaturesSnapshot, feature: Feature): string | null {
  if (feature.toggle === null) return NO_KEY_REASON;
  if (snapshot.transaction_pending) return PENDING_REASON;
  return null;
}

/** The state counts as the mockup's mono line «19 · 1 · 2 · 4», each figure named by its state. */
function Counts({ counts, id }: { counts: Record<FeatureState, number>; id: string }) {
  const { t } = useI18n();
  return (
    <span className="ds-diag-counts" id={id}>
      {FEATURE_STATES.map((state, index) => (
        <span key={state} data-state={state} title={t(FILTER_LABEL[state])}>
          {index > 0 && <span aria-hidden="true"> · </span>}
          <span className="ds-sr">{t(FILTER_LABEL[state])} </span>
          <b>{counts[state]}</b>
        </span>
      ))}
    </span>
  );
}

export function FeaturesView({
  snapshot,
  onToggle,
  alert,
  commands,
}: {
  snapshot: FeaturesSnapshot;
  /** Switching a feature to `enabled`; absent, the switch shows the plan only. */
  onToggle?: (feature: Feature, enabled: boolean) => void;
  /** A message for the selected feature's switch (a refused or stale write). */
  alert?: ReactNode;
  /** The configuration command panel (confirmation and job output) under the detail. */
  commands?: ReactNode;
}) {
  const { t } = useI18n();
  const [filter, setFilter] = useState<FeatureState | "all">("all");
  const [category, setCategory] = useState<FeatureCategory | "all">("all");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const { features } = snapshot;
  const counts = stateCounts(features);
  const byId = useMemo(() => new Map(features.map((item) => [item.id, item])), [features]);

  const needle = query.trim().toLowerCase();
  const visible = features.filter(
    (item) =>
      (filter === "all" || item.state === filter) &&
      (category === "all" || item.category === category) &&
      (!needle || `${item.name} ${t(item.name)} ${t(item.description)} ${item.id}`.toLowerCase().includes(needle)),
  );
  const current = visible.find((item) => item.id === selected) ?? visible[0] ?? null;
  const groups = FEATURE_CATEGORIES.map((key) => [key, visible.filter((item) => item.category === key)] as const).filter(
    ([, items]) => items.length > 0,
  );

  const link = (id: string) => {
    const item = byId.get(id);
    if (!item) return <span className="ds-diag-link" key={id}>{id}</span>;
    return (
      <button
        key={id}
        type="button"
        className="ds-diag-link"
        onClick={() => {
          setFilter("all");
          setCategory("all");
          setQuery("");
          setSelected(id);
        }}
      >
        <i className={STATE_DOT[item.state]} aria-hidden="true" />
        {t(item.name)}
        <span className="ds-sr"> · {t(STATE_LABEL[item.state])}</span>
      </button>
    );
  };

  const blocked = current ? switchBlocked(snapshot, current) : null;
  const on = current ? current.state !== "disabled" : false;
  const pill = (state: FeatureState | "all", label: ReactNode, name: string) => (
    <button
      key={state}
      type="button"
      className="ds-diag-fpill"
      aria-pressed={filter === state}
      aria-label={name}
      title={name}
      data-feature-filter={state}
      onClick={() => setFilter(state)}
    >
      {label}
    </button>
  );

  return (
    <div className="ds-diag-split">
      <section className="ds-panel ds-diag-master" id="features-list" aria-label={t("Список функций")}>
        <div className="ds-diag-tools">
          <label className="ds-diag-search">
            <Icon name="search" className="ds-ic-sm" />
            <input
              type="search"
              value={query}
              placeholder={t("Найти функцию…")}
              aria-label={t("Найти функцию")}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
          <select
            className="ds-diag-select"
            aria-label={t("Категория")}
            value={category}
            onChange={(event) => setCategory(event.target.value as FeatureCategory | "all")}
          >
            <option value="all">{t("Все категории")}</option>
            {FEATURE_CATEGORIES.map((key) => (
              <option key={key} value={key}>
                {t(CATEGORY_LABEL[key])}
              </option>
            ))}
          </select>
        </div>
        <div className="ds-diag-filters" role="group" aria-label={t("Фильтр по состоянию")}>
          {pill("all", `${t("Все")} ${features.length}`, `${t("Все")} ${features.length}`)}
          {FEATURE_STATES.map((state) =>
            pill(
              state,
              <>
                <i className={STATE_DOT[state]} aria-hidden="true" />
                {counts[state]}
              </>,
              `${t(FILTER_LABEL[state])} ${counts[state]}`,
            ),
          )}
        </div>
        <div className="ds-panel-body ds-diag-scroll" data-scroll="list" role="region" tabIndex={0} aria-label={t("Функции")}>
          {groups.length === 0 ? (
            <p className="ds-diag-none">{t("Нет функций для этого фильтра")}</p>
          ) : (
            groups.map(([key, items]) => (
              <div key={key} className="ds-diag-group" data-category={key}>
                <h3 className="ds-diag-group-label">{t(CATEGORY_LABEL[key])}</h3>
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="ds-diag-row"
                    data-feature={item.id}
                    data-state={item.state}
                    aria-pressed={current?.id === item.id}
                    onClick={() => setSelected(item.id)}
                  >
                    <i className={STATE_DOT[item.state]} aria-hidden="true" />
                    <span className="ds-diag-row-main">
                      <b>{t(item.name)}</b>
                      <small>{t(item.description)}</small>
                    </span>
                    <span className="ds-diag-row-end" title={item.state_reason ? `${t(STATE_LABEL[item.state])} · ${t(item.state_reason)}` : undefined}>
                      {item.toggle !== null && (
                        <span title={t("Переключается из консоли")} aria-hidden="true">
                          ⇄{" "}
                        </span>
                      )}
                      {item.state_reason ? (
                        <>
                          <span className="ds-sr">{t(STATE_LABEL[item.state])}: </span>
                          {t(item.state_reason)}
                        </>
                      ) : (
                        t(STATE_LABEL[item.state])
                      )}
                    </span>
                  </button>
                ))}
              </div>
            ))
          )}
        </div>
      </section>

      <section className="ds-panel ds-diag-detail" id="feature-detail" aria-label={t("Функция")}>
        <div className="ds-panel-body ds-diag-card" data-scroll="text" role="region" tabIndex={0} aria-label={t("Функция")}>
          {current === null ? (
            <p className="ds-diag-none">{t("Выберите функцию")}</p>
          ) : (
            <>
              <div className="ds-diag-head" data-feature={current.id}>
                <div className="ds-diag-head-main">
                  <div className="ds-diag-title">
                    <i className={STATE_DOT[current.state]} aria-hidden="true" />
                    <h2>{t(current.name)}</h2>
                    <span className="ds-chip" id="feature-state">
                      {t(CATEGORY_LABEL[current.category])} · {t(STATE_LABEL[current.state])}
                      {current.state_reason ? ` · ${t(current.state_reason)}` : ""}
                    </span>
                  </div>
                  <p className="ds-diag-desc">{t(current.description)}</p>
                </div>
                {current.toggle === null ? (
                  <span className="ds-chip" id="feature-switch-reason" title={t(NO_KEY_REASON)}>
                    {t("Только конфиг")}
                    <span className="ds-sr">: {t(NO_KEY_REASON)}</span>
                  </span>
                ) : (
                  <span className="ds-diag-switch">
                    <span aria-hidden="true">{on ? t("Вкл") : t("Выкл")}</span>
                    <Switch
                      id="feature-switch"
                      checked={on}
                      disabled={blocked !== null || onToggle === undefined}
                      describedBy={blocked !== null ? "feature-switch-reason" : undefined}
                      label={t("Функция «{name}»", { name: t(current.name) })}
                      onChange={(next) => onToggle?.(current, next)}
                    />
                  </span>
                )}
              </div>
              {blocked !== null && current.toggle !== null && (
                <p className="ds-diag-note" id="feature-switch-reason">
                  {t(blocked)}
                </p>
              )}
              {alert}

              <div className="ds-diag-box" id="feature-detail-ready">
                <div className="ds-diag-box-head">
                  <span>{t("Готовность")}</span>
                  <span className="ds-chip">{current.requirements.length}</span>
                </div>
                {current.state === "disabled" && (
                  <p className="ds-diag-note">
                    <b>{t("Функция выключена.")}</b> {t(current.off_effect)} {t("Требования показаны для справки.")}
                  </p>
                )}
                {current.requirements.length === 0 ? (
                  <span className="ds-diag-faint">{t("Требований нет")}</span>
                ) : (
                  current.requirements.map((item, index) => (
                    <div className="ds-diag-req" key={index} data-level={item.state}>
                      <i className={LEVEL_DOT[item.state]} aria-hidden="true" />
                      <div>
                        <b>
                          <span className="ds-sr">{t(LEVEL_WORD[item.state])}: </span>
                          {t(item.title)}
                        </b>
                        {item.detail && <code>{item.detail}</code>}
                      </div>
                    </div>
                  ))
                )}
              </div>

              <div className="ds-diag-subgrid">
                <div className="ds-diag-box" id="feature-detail-config">
                  <div className="ds-diag-box-head">
                    <span>{t("Конфигурация и источники")}</span>
                    <span className="ds-chip">{current.settings.length}</span>
                  </div>
                  {current.settings.length === 0 ? (
                    <span className="ds-diag-faint">{t("Функция не читает ключей конфигурации")}</span>
                  ) : (
                    <dl className="ds-diag-kv">
                      {current.settings.map((item) => (
                        <div className="ds-diag-kv-row" key={`${item.file}:${item.path.join(".")}`}>
                          <dt title={item.file}>{item.path.join(".")}</dt>
                          <dd>
                            {item.value === null ? (
                              <span className="ds-diag-faint">{t("не задано")}</span>
                            ) : item.present && parsedJson(item.value) !== undefined ? (
                              <JsonCode lines={jsonLines(parsedJson(item.value))} label={item.path.join(".")} />
                            ) : item.present ? (
                              item.value
                            ) : (
                              t(item.value)
                            )}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  <div className="ds-diag-sources">
                    {current.sources.map((item) => (
                      <span className="ds-chip" key={`${item.kind}:${item.path}`}>
                        {t(SOURCE_KIND[item.kind] ?? item.kind)}: <code>{item.path}</code>
                      </span>
                    ))}
                  </div>
                </div>

                <div className="ds-diag-box" id="feature-detail-links">
                  <div className="ds-diag-box-head">
                    <span>{t("Связи")}</span>
                    <span className="ds-chip">{current.depends_on.length + current.required_by.length}</span>
                  </div>
                  <div>
                    <div className="ds-diag-caption">{t("Зависит от")}</div>
                    <div className="ds-diag-links">{current.depends_on.length ? current.depends_on.map(link) : <span className="ds-diag-faint">{t("ничего")}</span>}</div>
                  </div>
                  <div>
                    <div className="ds-diag-caption">{t("Нужна для")}</div>
                    <div className="ds-diag-links">{current.required_by.length ? current.required_by.map(link) : <span className="ds-diag-faint">{t("ничего")}</span>}</div>
                  </div>
                </div>
              </div>

              {current.toggle !== null && (
                <div className="ds-diag-plan" id="feature-plan">
                  <div className="ds-diag-box-head">
                    <span>{t("План переключения")}</span>
                    <span className="ds-chip">
                      {current.toggle.file} › {current.toggle.path.join(".")}
                    </span>
                  </div>
                  <div className="ds-diag-plan-grid">
                    <span>
                      {t("Действие")}: <b>{on ? t("Выключить") : t("Включить")}</b>{" "}
                      <span>
                        ({t(STATE_LABEL[current.state])} → {t(STATE_LABEL[current.toggle.state_after])})
                      </span>
                    </span>
                    <span className="ds-diag-plan-ba">
                      {t("Сейчас")} <Counts counts={counts} id="feature-plan-before" /> → {t("После")}{" "}
                      <Counts counts={countsAfterToggle(features, current)} id="feature-plan-after" />
                    </span>
                    <button
                      type="button"
                      className="ds-btn ds-btn-sm ds-btn-primary"
                      disabled={blocked !== null || onToggle === undefined}
                      onClick={() => onToggle?.(current, !on)}
                    >
                      {t("Применить через подтверждение")}
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
          {commands}
        </div>
      </section>
    </div>
  );
}
