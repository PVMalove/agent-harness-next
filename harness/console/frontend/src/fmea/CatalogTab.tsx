/* «Каталог отказов» of the FMEA screen (v4 R9): the domain chips, the search and the list of the
   catalog's failure modes on the left; the card of the selected one on the right with its seven
   catalog fields and the copyable FMEA line, CLI and pytest commands. The arrow keys move the
   selection through the list. */
import type { KeyboardEvent } from "react";
import { useI18n } from "../i18n";
import type { FmeaEntry, FmeaSnapshot } from "../ws/fmea";
import { FMEA_DOMAINS } from "../ws/fmea";
import { CopyButton, Pill, Rich } from "./bits";
import { DOMAIN_LABEL, filterEntries } from "./model";
import type { DomainFilter } from "./model";

const rowId = (entry: FmeaEntry) => `fmea-row-${entry.id}`;

export function CatalogTab({ snapshot, domain, query, selected, onDomain, onQuery, onSelect }: {
  snapshot: FmeaSnapshot;
  domain: DomainFilter;
  query: string;
  selected: string | null;
  onDomain: (domain: DomainFilter) => void;
  onQuery: (query: string) => void;
  onSelect: (id: string) => void;
}) {
  const { t } = useI18n();
  const shown = filterEntries(snapshot.entries, domain, query);
  const current = shown.find((entry) => entry.id === selected) ?? shown[0] ?? null;
  const counts: Record<string, number> = { all: snapshot.entries.length };
  for (const item of snapshot.domains) counts[item.id] = item.count;
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const next = event.key === "ArrowDown" ? index + 1 : event.key === "ArrowUp" ? index - 1 : event.key === "Home" ? 0 : event.key === "End" ? shown.length - 1 : -2;
    if (next === -2) return;
    event.preventDefault();
    const target = shown[Math.max(0, Math.min(shown.length - 1, next))];
    if (!target) return;
    onSelect(target.id);
    document.getElementById(rowId(target))?.focus();
  };
  return (
    <div className="ds-fm-split ds-fm-split-catalog">
      <section className="ds-panel ds-fm-island" id="fmea-catalog" aria-labelledby="fmea-catalog-title">
        <div className="ds-fm-head">
          <h2 className="ds-fm-title" id="fmea-catalog-title">{t("Каталог режимов отказа")}</h2>
          <span className="ds-fm-meta" id="fmea-shown">
            {t("{shown} из {total}", { shown: shown.length, total: snapshot.entries.length })}
          </span>
        </div>
        <div className="ds-fm-chips" id="fmea-domains" role="group" aria-label={t("Домен")}>
          {(["all", ...FMEA_DOMAINS] as const).map((id) => (
            <button key={id} type="button" className="ds-fm-chip" aria-pressed={domain === id} data-domain={id} onClick={() => onDomain(id)}>
              {id === "all" ? t("Все") : t(DOMAIN_LABEL[id])}
              <small>{counts[id] ?? 0}</small>
            </button>
          ))}
        </div>
        <label className="ds-search ds-fm-search">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <span className="ds-sr">{t("Поиск по каталогу")}</span>
          <input
            id="fmea-search"
            className="ds-input"
            type="search"
            value={query}
            placeholder={t("slug, GUID, FmeaId, recovery или тест…")}
            onChange={(event) => onQuery(event.target.value)}
          />
        </label>
        <div className="ds-fm-list" id="fmea-list" data-scroll="list" role="region" tabIndex={-1} aria-label={t("Режимы отказа")}>
          {shown.length === 0 ? (
            <p className="ds-fm-none">{t("Записи по запросу не найдены.")}</p>
          ) : (
            shown.map((entry, index) => (
              <button
                key={entry.id}
                id={rowId(entry)}
                type="button"
                className="ds-fm-row"
                data-fmea={entry.title}
                aria-pressed={current?.id === entry.id}
                tabIndex={current?.id === entry.id ? 0 : -1}
                onClick={() => onSelect(entry.id)}
                onKeyDown={(event) => move(event, index)}
              >
                <span className="ds-fm-row-main">
                  <span className="ds-fm-row-title">{entry.title}</span>
                  <span className="ds-fm-row-sub">
                    FmeaId.{entry.member} · {entry.id.slice(0, 8)}
                  </span>
                </span>
                <Pill tone={entry.test_found === false ? "warn" : "ok"}>{t(DOMAIN_LABEL[entry.domain])}</Pill>
              </button>
            ))
          )}
        </div>
      </section>
      {current ? <Detail entry={current} snapshot={snapshot} /> : (
        <section className="ds-panel ds-fm-island" id="fmea-detail" aria-label={t("Карточка режима отказа")}>
          <p className="ds-fm-none">{t("Выберите режим отказа в списке.")}</p>
        </section>
      )}
    </div>
  );
}

function Detail({ entry, snapshot }: { entry: FmeaEntry; snapshot: FmeaSnapshot }) {
  const { t } = useI18n();
  const hooks = snapshot.hooks.filter((hook) => hook.fmea_id === entry.id).map((hook) => hook.reason_code);
  return (
    <section className="ds-panel ds-fm-island" id="fmea-detail" aria-labelledby="fmea-detail-title" data-fmea={entry.title}>
      <div className="ds-fm-head">
        <div className="ds-fm-head-main">
          <h2 className="ds-fm-title ds-fm-mono-title" id="fmea-detail-title">{entry.title}</h2>
          <Pill tone="ok" strong>{t(DOMAIN_LABEL[entry.domain])}</Pill>
        </div>
        <div className="ds-fm-actions">
          <CopyButton id="fmea-copy-id" text={`FMEA: ${entry.id} (${entry.title})`} label={t("Копировать FMEA")} target="fmea-guid" />
          <CopyButton id="fmea-copy-show" text={entry.show_command} label={t("Копировать CLI")} />
        </div>
      </div>
      <div className="ds-fm-meta-strip">
        <span>
          GUID: <b id="fmea-guid">{entry.id}</b>
        </span>
        <span>
          Enum: <b>FmeaId.{entry.member}</b>
        </span>
        <span>
          {t("Бюджет")}: <b>{t("до {count} попыток", { count: snapshot.budget })}</b>
        </span>
        {hooks.length > 0 && (
          <span>
            {t("Код хука")}: <b>{hooks.join(", ")}</b>
          </span>
        )}
      </div>
      <div className="ds-fm-detail" data-scroll="text" role="region" tabIndex={0} aria-label={t("Поля записи каталога")}>
        <div className="ds-fm-block" data-tone="ok" id="fmea-recovery">
          <div className="ds-fm-block-head">
            <span className="ds-fm-label ds-fm-label-ok">{t("Сценарий восстановления (recovery → remedy)")}</span>
            <CopyButton text={entry.recovery} label={t("Копировать")} ghost />
          </div>
          <p>
            <b>
              <Rich text={entry.recovery} />
            </b>
          </p>
        </div>
        <div className="ds-fm-block">
          <span className="ds-fm-label">{t("Проявление отказа (mode)")}</span>
          <p>
            <Rich text={entry.mode} />
          </p>
        </div>
        <div className="ds-fm-block">
          <span className="ds-fm-label">{t("Обнаружение в харнессе (detection)")}</span>
          <p>
            <Rich text={entry.detection} />
          </p>
        </div>
        <div className="ds-fm-block" data-tone="warn">
          <span className="ds-fm-label ds-fm-label-warn">{t("Остаточный риск (residual_risk)")}</span>
          <p>
            <Rich text={entry.residual_risk} />
          </p>
        </div>
        <div className="ds-fm-block" id="fmea-test">
          <div className="ds-fm-block-head">
            <span className="ds-fm-label">{t("Автотест восстановления (pytest -m fmea)")}</span>
            {entry.test_found === false && <Pill tone="warn">{t("тест не найден")}</Pill>}
            {entry.test_found === null && <Pill tone="idle">{t("тесты не поставлены")}</Pill>}
            <CopyButton id="fmea-copy-pytest" text={entry.pytest_command} label={t("Копировать pytest")} ghost />
          </div>
          <code className="ds-fm-node">{entry.test}</code>
        </div>
      </div>
    </section>
  );
}
