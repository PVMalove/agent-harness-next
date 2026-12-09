/* FMEA, design v4 R9 (docs/rfc/web-console-v4.md §3): four summary cards and three pill tabs.
   «Каталог отказов»: the failure modes of harness/fmea/catalog.toml with domain chips, search and
   the card of the selected one. «Контур срабатываний и RCA»: the ADR 0041 / 0046 contract, the
   trigger feed of the project's FMEA journal and the coverage of the harness areas.
   «Целостность и команды»: the integrity of the catalog artifacts, the domains (a click filters
   the catalog) and the catalog commands to copy. The facts are those of fmea.snapshot; the job
   catalog has no FMEA command, so the page runs nothing. «Проверить каталог» rebuilds the
   snapshot on the server. */
import { useState } from "react";
import { PageHeader, PipeTabs, ScreenState } from "../ds";
import { CatalogTab } from "../fmea/CatalogTab";
import { IntegrityTab } from "../fmea/IntegrityTab";
import { Kpis } from "../fmea/Kpis";
import { LoopTab } from "../fmea/LoopTab";
import { checks, filterEntries, worst } from "../fmea/model";
import type { DomainFilter } from "../fmea/model";
import { Icon } from "../icons";
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { TabPanel } from "../views/Tabs";
import { parseFmea } from "../ws/fmea";

type Tab = "catalog" | "loop" | "integrity";

export function Fmea() {
  const { t, plural, section } = useI18n();
  const fmea = useScreen({ type: "fmea.snapshot" }, parseFmea);
  const data = fmea.data;
  const [tab, setTab] = useState<Tab>("catalog");
  const [domain, setDomain] = useState<DomainFilter>("all");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);

  const shown = data ? filterEntries(data.entries, domain, query) : [];
  const entry = data ? (shown.find((item) => item.id === selected) ?? shown[0] ?? data.entries.find((item) => item.id === selected) ?? data.entries[0] ?? null) : null;
  const tones = data ? checks(data).map((check) => check.tone) : [];
  const passed = tones.filter((tone) => tone === "ok").length;

  const open = (id: string) => {
    setSelected(id);
    setDomain("all");
    setQuery("");
    setTab("catalog");
  };
  const filter = (next: DomainFilter) => {
    setDomain(next);
    setQuery("");
    setTab("catalog");
  };

  const tabs = [
    {
      id: "catalog",
      label: t("Каталог отказов"),
      badge: data ? <><i className={`ds-dot ds-dot-${data.integrity.catalog.state === "ok" ? "ok" : "err"}`} />{data.entries.length}</> : undefined,
    },
    { id: "loop", label: t("Контур срабатываний и RCA"), badge: "ADR 0046" },
    {
      id: "integrity",
      label: t("Целостность и команды"),
      badge: data ? <><i className={worst(tones) === "idle" ? "ds-dot" : `ds-dot ds-dot-${worst(tones)}`} />{passed}/4</> : undefined,
    },
  ];
  return (
    <div className="ds-page ds-fit ds-fm-page" data-section="FMEA">
      <PageHeader
        title={section("FMEA")}
        subtitle={t("Проверенные сценарии восстановления, автотесты, контур остановок ADR 0046 и целостность каталога.")}
        actions={
          <>
            {data && (
              <span className="ds-head-note ds-fm-mono" id="fmea-note" title={`${fmea.cached ? t("Кэш") : t("Новый снимок")} · ${fmea.ageSeconds ?? 0} s`}>
                {data.catalog_path.split("/").pop()} · {plural(data.entries.length, ["запись", "записи", "записей"], ["entry", "entries"])}
              </span>
            )}
            <button id="fmea-refresh" className="ds-btn" type="button" onClick={() => fmea.refresh(true)} disabled={fmea.loading && data !== null}>
              <Icon name="refresh" className="ds-ic-sm" /> {t("Проверить каталог")}
            </button>
          </>
        }
      />

      <ScreenState screen={fmea} noun="Каталог FMEA недоступен" />
      {data?.error && (
        <p className="ds-alert ds-alert-err" role="alert" id="fmea-error">
          {t("○ Каталог FMEA не читается: ")}
          {data.error}
        </p>
      )}

      <Kpis snapshot={data} />

      <div className="ds-tabs-bar">
        <PipeTabs id="fmea" label={t("Разделы FMEA")} tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
      </div>

      <TabPanel id="fmea" tab="catalog" value={tab} className="ds-tabpanel ds-fm-tab">
        {data && (
          <CatalogTab
            snapshot={data}
            domain={domain}
            query={query}
            selected={entry?.id ?? null}
            onDomain={setDomain}
            onQuery={setQuery}
            onSelect={setSelected}
          />
        )}
      </TabPanel>
      <TabPanel id="fmea" tab="loop" value={tab} className="ds-tabpanel ds-fm-tab">
        {data && <LoopTab snapshot={data} onOpen={open} />}
      </TabPanel>
      <TabPanel id="fmea" tab="integrity" value={tab} className="ds-tabpanel ds-fm-tab">
        {data && <IntegrityTab snapshot={data} entry={entry} onDomain={filter} />}
      </TabPanel>
    </div>
  );
}
