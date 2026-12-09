/* The shell of the design system v3 (docs/rfc/web-console-v3.md): top bar, the collapsible rail,
   a mobile drawer and the footer. Pages render into main#content. */
import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useLocation, useNavigate } from "react-router";
import { CommandPalette } from "./CommandPalette";
import type { PaletteEntry } from "./CommandPalette";
import { Icon } from "./icons";
import { ChevronDown, NavIcon, SearchIcon, ThemeIcon } from "./navIcons";
import { useI18n } from "./i18n";
import { DS_ROUTES, HIDDEN_LABELS, NAV_GROUPS, SHORTCUTS, href, navGroupOf, navItemOf } from "./navigation";
import type { NavItem } from "./navigation";
import { THEME_LABEL, applyTheme, effectiveTheme, flipTheme, readTheme } from "./theme";
import { useConsole } from "./useConsole";
import type { HomeSnapshot } from "./ws/types";

export const COLLAPSED_KEY = "harness-nav-collapsed";

/** The routes that do not work without the runtime: they show its start command. */
const RUNTIME_ROUTES = new Set(["", "orchestration", "recovery", "container-route"]);

/** A semver pre-release suffix (`2.1.0-rc.1` -> "rc.1"), else null: the badge shows only then. */
export function preRelease(version: string): string | null {
  const match = /^v?\d+\.\d+\.\d+-([0-9A-Za-z.-]+)(?:\+[0-9A-Za-z.-]+)?$/.exec(version.trim());
  return match ? match[1]! : null;
}

interface Counter {
  text: string;
  css: string;
}

/** The menu counters of the mockup, each from the Home snapshot; no counter without data. */
export function menuCounter(route: string, snapshot: HomeSnapshot | null): Counter | null {
  if (snapshot === null) return null;
  if (route === "diagnostics") {
    const { fail, warn } = snapshot.health;
    if (fail) return { text: String(fail), css: "err" };
    return warn ? { text: String(warn), css: "warn" } : null;
  }
  if (route === "update-harness" || route === "harness") {
    const drift = snapshot.drift_counts?.total ?? 0;
    return drift ? { text: String(drift), css: "warn" } : null;
  }
  if (route === "repo-map") {
    const tier = snapshot.repo_map.tier;
    return tier ? { text: tier, css: tier === "full" ? "full" : "warn" } : null;
  }
  return null;
}

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

export interface AppShellProps {
  /** The connection chip in the header. */
  chip?: ReactNode;
  /** The connection banner above the navigation. */
  banner?: ReactNode;
  /** A connection page (no server, error, empty) is on screen: it keeps the old page style. */
  connectionPage?: boolean;
  /** Entries the ⌘K palette lists after the sections. */
  paletteExtra?: readonly PaletteEntry[];
  children: ReactNode;
}

const NO_EXTRA: readonly PaletteEntry[] = [];

export function AppShell({ chip, banner, connectionPage = false, paletteExtra = NO_EXTRA, children }: AppShellProps) {
  const { t, section, language, setLanguage } = useI18n();
  const { state } = useConsole();
  const snapshot = state.snapshot;
  const version = snapshot?.harness_version ?? "";
  const channel = version ? preRelease(version) : null;
  const project = snapshot?.project ?? null;
  // Only a runtime store needs the runtime; its start command is set when it did not answer.
  const store = snapshot?.store ?? null;
  const runtimeStore = store?.authority === "runtime-store";
  const startCommand = runtimeStore ? (store?.start_command ?? "") : "";
  const [copied, setCopied] = useState("");
  const copyStartCommand = () => {
    void navigator.clipboard?.writeText(startCommand).then(
      () => setCopied(startCommand),
      () => setCopied(""),
    );
  };
  const location = useLocation();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [folded, setFolded] = useState<string[]>([]);
  const [palette, setPalette] = useState(false);
  const toggleGroup = (label: string) =>
    setFolded((groups) => (groups.includes(label) ? groups.filter((group) => group !== label) : [...groups, label]));
  const [theme, setTheme] = useState(readTheme);
  useEffect(() => applyTheme(theme), [theme]);
  const current = location.pathname.replace(/^\/+/, "").split("/")[0] ?? "";
  const selected = navItemOf(current);
  const legacyPage = connectionPage || !DS_ROUTES.has(current);
  const menuLabel = useCallback((item: NavItem): string => (item.label ? t(item.label) : section(item.section)), [t, section]);
  const pageLabel = HIDDEN_LABELS[current] ? t(HIDDEN_LABELS[current]!) : menuLabel(selected);

  const returnFocus = useRef(false);
  useEffect(() => {
    document.body.classList.toggle("nav-open", open);
    // The opened mobile rail takes the focus; closed, it is hidden and leaves the tab order. Esc
    // hands the focus back to the menu button once the column behind the rail is no longer inert.
    if (open) document.querySelector<HTMLElement>("#navigation [aria-current=page], #navigation a")?.focus();
    else if (returnFocus.current) document.getElementById("menu-toggle")?.focus();
    returnFocus.current = false;
  }, [open]);

  useEffect(() => {
    document.body.classList.toggle("nav-collapsed", collapsed);
    try {
      localStorage.setItem(COLLAPSED_KEY, collapsed ? "1" : "0");
    } catch {
      /* Storage is optional. */
    }
  }, [collapsed]);

  useEffect(() => {
    setOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    document.title = `Harness Console · ${pageLabel}`;
  }, [pageLabel]);

  const onKey = useCallback(
    (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPalette((value) => !value);
        return;
      }
      const target = event.target as HTMLElement | null;
      if (target?.closest?.("input,textarea,select,[contenteditable=true]")) return;
      if (event.key === "Escape") {
        if (document.body.classList.contains("nav-open")) {
          returnFocus.current = true;
          setOpen(false);
        }
        return;
      }
      // A key typed in an open dialog (a confirmation, a drawer) belongs to it, never to navigation.
      if (event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open], .ds-pal-scrim")) return;
      if (event.key === "[") {
        setCollapsed((value) => !value);
        return;
      }
      const route = SHORTCUTS[event.key];
      if (route !== undefined) navigate(`/${route}`);
    },
    [navigate],
  );

  useEffect(() => {
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onKey]);

  const collapseLabel = collapsed ? t("Развернуть меню") : t("Свернуть меню");

  const shown = effectiveTheme(theme);
  const groupOf = navGroupOf(current);
  const head = project?.commit ? project.commit.slice(0, 8) : "";

  return (
    <div className="ds-app" id="app" data-collapsed={collapsed ? "1" : undefined}>
      <a
        className="ds-skip"
        href="#content"
        onClick={(event) => {
          event.preventDefault();
          document.getElementById("content")?.focus();
        }}
      >
        {t("Перейти к содержимому")}
      </a>
      {/* A div, not <nav>: the old sheet styles every nav element. */}
      <aside id="navigation" className="ds-rail" role="navigation" aria-label={t("Разделы консоли")}>
        <div className="ds-ws">
          <button
            id="nav-collapse"
            className="ds-ws-mark"
            type="button"
            aria-label={collapseLabel}
            title={`${collapseLabel} ([)`}
            aria-expanded={!collapsed}
            aria-controls="navigation"
            onClick={() => setCollapsed(!collapsed)}
          >
            <span aria-hidden="true">{collapsed ? "H›" : "H‹"}</span>
          </button>
          <div className="ds-ws-meta ds-brand">
            <b>Harness next</b>
            <span>{project?.name ?? (version || "")}</span>
          </div>
        </div>
        <button
          id="palette-open"
          className="ds-side-search"
          type="button"
          title={`${t("Поиск и команды")} (⌘K)`}
          aria-haspopup="dialog"
          onClick={() => setPalette(true)}
        >
          <SearchIcon />
          <span>{t("Поиск…")}</span>
          <kbd aria-hidden="true">⌘K</kbd>
        </button>
        <div className="ds-side-nav">
          {NAV_GROUPS.map((group) => {
            const isFolded = folded.includes(group.label);
            return (
              <div className={isFolded ? "ds-nav-group ds-folded" : "ds-nav-group"} key={group.label}>
                <button
                  type="button"
                  className="ds-nav-label"
                  aria-expanded={!isFolded}
                  onClick={() => toggleGroup(group.label)}
                >
                  <span>{t(group.label)}</span>
                  <ChevronDown />
                </button>
                <div className="ds-nav-items">
                  {group.items.map((item) => {
                    const counter = menuCounter(item.route, snapshot);
                    return (
                      <a
                        key={item.route}
                        className="ds-nav-link"
                        href={href(item.route)}
                        title={counter ? `${menuLabel(item)} · ${counter.text}` : menuLabel(item)}
                        aria-current={item === selected ? "page" : undefined}
                        onClick={() => setOpen(false)}
                      >
                        <NavIcon route={item.route} />
                        <span className="ds-nav-text">{menuLabel(item)}</span>
                        {counter ? (
                          <span className={`ds-count ds-count-${counter.css}`} aria-hidden="true" data-route={item.route}>
                            {counter.css === "plain" ? null : <i className={`ds-dot ds-dot-${counter.css === "full" ? "ok" : counter.css}`} />}
                            <span className="ds-count-text">{counter.text}</span>
                          </span>
                        ) : null}
                      </a>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
        <div className="ds-side-foot">
          <button
            id="theme-toggle"
            className="ds-side-util"
            type="button"
            aria-label={`${t(THEME_LABEL[shown])} · ${t("сменить тему")}`}
            title={t(THEME_LABEL[shown])}
            onClick={() => setTheme(flipTheme(theme))}
          >
            <ThemeIcon dark={shown === "dark"} />
            <span className="ds-side-util-text">{shown === "dark" ? t("Тёмная") : t("Светлая")}</span>
          </button>
          <button
            id="language-toggle"
            className="ds-side-util ds-lang"
            type="button"
            aria-label={`${language.toUpperCase()} · ${language === "ru" ? t("Переключить на английский") : t("Переключить на русский")}`}
            onClick={() => setLanguage(language === "ru" ? "en" : "ru")}
          >
            <b>{language.toUpperCase()}</b>
          </button>
        </div>
      </aside>
      <div id="nav-scrim" className="ds-scrim" hidden={!open} onClick={() => setOpen(false)} />
      <div className="ds-col" inert={open}>
        <header className="ds-top">
          <div className="ds-top-l">
            <button
              id="menu-toggle"
              className="ds-icon-btn ds-menu-toggle"
              type="button"
              aria-label={open ? t("Закрыть меню") : t("Открыть меню")}
              aria-expanded={open}
              aria-controls="navigation"
              onClick={() => setOpen(!open)}
            >
              <Icon name="menu" className="ds-ic" />
            </button>
            <div className="ds-crumb">
              <span>{t(groupOf.label)}</span>
              <span className="ds-sep" aria-hidden="true">
                /
              </span>
              <b>{pageLabel}</b>
            </div>
          </div>
          <div className="ds-top-r">
            {head ? (
              <span id="head" className="ds-branch" title={`HEAD ${head}`}>
                ⎇ {head}
              </span>
            ) : null}
            {project?.branch ? (
              <span id="branch" className="ds-branch" title={project.branch}>
                <Icon name="branch" className="ds-ic-xs" />
                <span className="ds-where-text">{project.branch}</span>
              </span>
            ) : null}
            {runtimeStore ? (
              <span id="runtime-state" className={`ds-top-meta runtime-state ${startCommand ? "err" : "ok"}`} role="status">
                <i className={`ds-dot ${startCommand ? "ds-dot-err" : "ds-dot-ok"}`} />
                {startCommand ? t("Runtime: не отвечает") : t("Runtime: работает")}
              </span>
            ) : null}
            {chip}
            {version ? (
              <span id="harness-version" className="ds-top-meta ds-mono" title={t("Версия Harness")}>
                {version}
                {channel ? <span className="ds-channel">pre-release</span> : null}
              </span>
            ) : null}
          </div>
        </header>
        {banner}
        <main id="content" tabIndex={-1} className={legacyPage ? "ds-main ds-main--legacy" : "ds-main"}>
          {startCommand && RUNTIME_ROUTES.has(current) ? (
            <div className="ds-alert ds-alert-err runtime-down" role="alert">
              <span>{t("Без runtime оркестрация не работает. Запустите его вне песочницы агента:")}</span>
              <code className="ds-mono">{startCommand}</code>
              <button className="ds-btn ds-btn-sm" type="button" onClick={copyStartCommand}>
                <Icon name="copy" className="ds-ic-sm" /> {t("Скопировать команду")}
              </button>
              {copied === startCommand ? (
                <span className="ds-muted" role="status">
                  {t("Команда скопирована")}
                </span>
              ) : null}
            </div>
          ) : null}
          {children}
        </main>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} onGo={(route) => navigate(`/${route}`)} extra={paletteExtra} menuLabel={menuLabel} />
    </div>
  );
}
