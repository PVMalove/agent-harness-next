/* Help (#/help), design v4 R13: seven tabs (Start, Sections, Keys, Statuses, Safety, FAQ,
   Documentation) built on the client from the seven Markdown sections of help.snapshot, one search
   over every block of every tab, and the "read next" tiles. The counters of the summary and the
   tabs are counted from the data (menu sections, SHORTCUTS, list items of the guide); nothing is
   invented. The page only reads. */
import { useState } from "react";
import { blockText, blocks, countItems, Markdown } from "../help/Markdown";
import { Loading, PageHeader, Panel, PipeTabs, RelatedTiles } from "../ds";
import type { Tile } from "../ds";
import { useI18n } from "../i18n";
import { Icon } from "../icons";
import { NAV_GROUPS, NAV_ITEMS, SHORTCUTS, href } from "../navigation";
import { useScreen } from "../screens/useScreen";
import { NoData } from "../steps/ActivityViews";
import { useConsole } from "../useConsole";
import { parseHelp } from "../ws/projectScreens";
import { TabPanel } from "../views/Tabs";

type Tab = "start" | "sections" | "keys" | "statuses" | "safety" | "faq" | "docs";
/** The tabs with their Russian and English names (a tab name alone is not a catalog string) and the
    guide section each one shows, by its place in kernel/help_text.py (the same in ru and en):
    window, sections, keys, statuses, safety, documentation, FAQ. «Начало» also shows the intro. */
const TABS: readonly (readonly [Tab, string, string, number, string])[] = [
  ["start", "Начало", "Start", 0, "help"],
  ["sections", "Разделы", "Sections", 1, "grid"],
  ["keys", "Клавиши", "Keys", 2, "terminal"],
  ["statuses", "Статусы", "Statuses", 3, "check"],
  ["safety", "Безопасность", "Safety", 4, "shield"],
  ["faq", "Вопросы", "Questions", 6, "info"],
  ["docs", "Документация", "Documentation", 5, "reports"],
];
const TILE_TEXT: Readonly<Record<Tab, string>> = {
  start: "Схема окна и порядок чтения",
  sections: "Все разделы консоли по группам",
  keys: "Переходы между разделами и общие сочетания",
  statuses: "Значки сессий и проверок",
  safety: "Что консоль не делает без подтверждения",
  faq: "Почему «пропущено» не успех и что такое stale",
  docs: "Команды CLI и файлы с подробностями",
};
/** The mockup quick links: route, icon and title. */
const QUICK: readonly (readonly [string, string, string])[] = [
  ["diagnostics", "pulse", "Проверить здоровье"],
  ["update-harness", "refresh", "Открыть обновление"],
  ["repo-map", "map", "Изучить Repo Map"],
  ["configuration", "settings", "Настроить Harness"],
];
const PILLARS: readonly (readonly [string, string])[] = [
  ["Наблюдай", "Сессии, dispatch, heartbeat и события."],
  ["Проверяй", "Health, QA evidence, Release Gate."],
  ["Решай", "Подтверждения, повторы, передача человеку."],
];
const KEY_ROUTES = Object.entries(SHORTCUTS);
const SHORTCUT_OF = new Map(KEY_ROUTES.map(([key, route]) => [route, key]));

/** The `### question` blocks of the FAQ section, each followed by its answer. */
function faqItems(markdown: string): [string, string][] {
  return markdown.split("\n### ").slice(1).map((block) => {
    const [question = "", ...answer] = block.split("\n");
    return [question.trim(), answer.join("\n").trim()];
  });
}

export function Help() {
  const { t, section, language } = useI18n();
  const { snapshot } = useConsole();
  const screen = useScreen({ type: "help.snapshot", params: { language } }, parseHelp);
  const guide = screen.data;
  const sections = guide?.sections ?? [];
  const [tab, setTab] = useState<Tab>("start");
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const name = (entry: (typeof TABS)[number]) => (language === "en" ? entry[2] : entry[1]);
  const title = (route: string) => {
    const item = NAV_ITEMS.find((candidate) => candidate.route === route)!;
    return item.label ? t(item.label) : section(item.section);
  };
  const markdown = (at: number) => sections[at]?.markdown ?? "";
  const faq = faqItems(markdown(6));
  const counts: Partial<Record<Tab, number>> = {
    sections: NAV_ITEMS.length,
    keys: KEY_ROUTES.length,
    statuses: countItems(markdown(3)),
    safety: countItems(markdown(4)),
    faq: faq.length,
    docs: countItems(markdown(5)),
  };
  const version = snapshot?.harness_version ?? null;
  const health = snapshot ? snapshot.health.ok + snapshot.health.warn + snapshot.health.fail + snapshot.health.skipped : null;
  const quickFact = (route: string) => {
    const none = <NoData why={t("Снимок Главной ещё не получен")} />;
    if (route === "diagnostics") return health === null ? none : t("{count} проверок", { count: health });
    if (route === "update-harness") return snapshot?.drift_counts ? t("{count} изменений пакета", { count: snapshot.drift_counts.total }) : none;
    if (route === "repo-map") {
      const map = snapshot?.repo_map.head_map ?? null;
      return map ? t("{count} файлов", { count: map.files }) : snapshot ? t("карты для HEAD нет") : none;
    }
    return "project.json";
  };
  const quickCaption = (route: string) => (
    <>
      {quickFact(route)} · #/{route}
    </>
  );
  const tabEntry = TABS.find((entry) => entry[0] === tab)!;
  const tiles: Tile[] = TABS.filter((entry) => entry[0] !== tab).map((entry) => ({
    key: entry[0], icon: entry[4], title: name(entry), count: counts[entry[0]], text: t(TILE_TEXT[entry[0]]),
  }));
  const guideBody = (at: number, label: string, extra?: React.ReactNode) => (
    <Panel id={`help-section-${at}`} fill scroll="text" title={sections[at]?.title ?? label} label={sections[at]?.title ?? label}>
      {extra}
      {sections[at] ? <Markdown text={sections[at]!.markdown} title={sections[at]!.title} /> : screen.error ? <p className="ds-empty" /> : <Loading label={t("Справка загружается…")} />}
    </Panel>
  );
  const hits = needle
    ? sections.map((item, at) => ({ item, at, found: blocks(item.markdown).filter((block) => blockText(block).includes(needle)).length })).filter((hit) => hit.found > 0)
    : [];
  const body = (() => {
    if (needle) {
      return (
        <Panel id="help-search-results" fill scroll="list" title={t("Найдено в справке")} count={hits.length} label={t("Найдено в справке")}>
          {hits.length === 0 ? <p className="ds-empty">{t("Ничего не найдено")}</p> : hits.map(({ item, at }) => (
            <div key={at}><h3 className="ds-rel-title ds-pad">{item.title}</h3><Markdown text={item.markdown} match={needle} /></div>
          ))}
        </Panel>
      );
    }
    switch (tab) {
      case "start":
        return (
          <>
            <div className="ds-split">
              <Panel id="help-intro" fill scroll="text" title={`${t("Справка по консоли")}${version ? ` · ${version}` : ""}`} meta={<span className="ds-mono">{t("оболочка над CLI harness")}</span>} label={t("Справка")}>
                {/* The panel title already names the guide: the intro's own first heading is dropped. */}
                {guide && <Markdown text={guide.intro.replace(/^#{1,6} [^\n]*\n+/, "")} />}
                <div className="ds-pillars">{PILLARS.map(([head, text]) => (<div key={head}><b>{t(head)}</b><span>{t(text)}</span></div>))}</div>
                {sections[0] && <Markdown text={sections[0].markdown} />}
              </Panel>
              <Panel fill scroll="list" title={t("Быстрые ссылки")} meta={t("переход по проекту")} label={t("Быстрые ссылки")}>
                <ul className="ds-quick-list">{QUICK.map(([route, icon, label]) => (
                  <li key={route}><a className="ds-row ds-quick" href={href(route)}>
                    <span className="ds-tile-icon"><Icon name={icon} className="ds-ic" /></span>
                    <span className="ds-row-main"><b className="ds-row-title">{t(label)}</b><small className="ds-row-sub ds-mono">{quickCaption(route)}</small></span>
                    <Icon name="chevron" className="ds-ic-sm ds-tile-go" />
                  </a></li>))}</ul>
              </Panel>
            </div>
            <RelatedTiles id="help-next" title={t("Читать дальше")} meta={<span className="ds-mono">{t("{count} разделов", { count: tiles.length })}</span>} tiles={tiles} onSelect={(key) => setTab(key as Tab)} />
          </>
        );
      case "sections":
        return (
          <>
            <div className="ds-grid-3">{NAV_GROUPS.map((group) => (
              <Panel key={group.label} title={t(group.label)} count={group.items.length}>
                <ul className="ds-rows">{group.items.map((item) => (
                  <li key={item.route}><a className="ds-row ds-quick" href={href(item.route)}>
                    <Icon name={item.icon} className="ds-ic" />
                    <span className="ds-row-main"><b className="ds-row-title">{title(item.route)}</b><small className="ds-row-sub">#/{item.route}</small></span>
                    {SHORTCUT_OF.has(item.route) ? <kbd className="ds-kbd">{SHORTCUT_OF.get(item.route)}</kbd> : null}
                  </a></li>))}</ul>
              </Panel>))}</div>
            {guideBody(1, name(tabEntry))}
          </>
        );
      case "keys":
        return (
          <>
            <Panel title={t("Горячие клавиши")} meta={t("работают вне полей ввода")}>
              <div className="ds-key-grid">{KEY_ROUTES.map(([key, route]) => (<div key={key}><kbd className="ds-kbd">{key}</kbd><span>{title(route)}</span></div>))}</div>
            </Panel>
            {guideBody(2, name(tabEntry))}
          </>
        );
      case "faq":
        return (
          <Panel id="help-faq" fill scroll="list" title={sections[6]?.title ?? name(tabEntry)} count={faq.length} label={name(tabEntry)}>
            <div className="ds-faq">{faq.map(([question, answer]) => (<details key={question}><summary>{question}</summary><p>{answer}</p></details>))}</div>
          </Panel>
        );
      default:
        return guideBody(tabEntry[3], name(tabEntry));
    }
  })();
  return (
    <div className="ds-page ds-fit" data-section="Help">
      <PageHeader
        title={section("Help")}
        subtitle={t("Как устроена консоль: разделы, клавиши, статусы и правила безопасности.")}
        actions={<>
          <span className="ds-head-note">{t("Справка ничего не запускает")}</span>
          <button className="ds-btn" type="button" title={t("Документация консоли")} onClick={() => { setQuery(""); setTab("docs"); }}>
            README
          </button>
        </>}
      />
      {screen.error && !guide && (
        <p className="ds-alert ds-alert-err" role="alert" data-code={screen.error.code}>{t("Справка недоступна:")} {screen.error.message || screen.error.code}</p>
      )}
      <div className="ds-help-search">
        <label className="ds-search ds-search-island">
          <Icon name="search" className="ds-ic-sm" />
          <input className="ds-input" type="search" aria-label={t("Поиск по справке")} placeholder={t("Поиск по справке: раздел, клавиша, статус, команда…")}
            value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        <button className="ds-btn" type="button" disabled={!query} onClick={() => setQuery("")}>{t("Сбросить")}</button>
      </div>
      <div className="ds-tabs-bar">
        <PipeTabs id="help" label={section("Help")} value={tab} onChange={(id) => { setTab(id as Tab); setQuery(""); }}
          tabs={TABS.map((entry) => ({ id: entry[0], label: name(entry), count: counts[entry[0]] }))} />
        <span className="ds-tabs-meta ds-mono">help.snapshot · {language.toUpperCase()}</span>
      </div>
      {/* Every tab names an existing panel (aria-controls); only the chosen one has content. */}
      {TABS.map(([id]) => (
        <TabPanel key={id} id="help" tab={id} value={tab} className="ds-tabpanel">
          {body}
        </TabPanel>
      ))}
    </div>
  );
}
