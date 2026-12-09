/* The global ⌘K palette of design v4: jump to a section, or to an extra entry a screen adds (FMEA
   failure modes, ADR). It only navigates; it never runs a command. */
import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import { useI18n } from "./i18n";
import { NAV_GROUPS } from "./navigation";
import type { NavItem } from "./navigation";

export interface PaletteEntry {
  /** The chip on the right: a menu group, «FMEA», «ADR». */
  tag: string;
  title: string;
  /** The mono line under the title: a route, an id, a path. */
  sub: string;
  /** The hash route the entry opens, without "#/". */
  route: string;
}

/** The most entries the palette lists at once. */
export const PALETTE_LIMIT = 12;

/** The entries matching `query` (case-insensitive, over tag, title and sub), at most PALETTE_LIMIT. */
export function filterEntries(entries: readonly PaletteEntry[], query: string): PaletteEntry[] {
  const needle = query.trim().toLowerCase();
  return entries
    .filter((entry) => !needle || `${entry.tag} ${entry.title} ${entry.sub}`.toLowerCase().includes(needle))
    .slice(0, PALETTE_LIMIT);
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onGo: (route: string) => void;
  /** Extra entries after the sections. */
  extra?: readonly PaletteEntry[];
  menuLabel: (item: NavItem) => string;
}

export function CommandPalette({ open, onClose, onGo, extra = [], menuLabel }: CommandPaletteProps) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const opener = useRef<Element | null>(null);

  const entries = useMemo<PaletteEntry[]>(
    () => [
      ...NAV_GROUPS.flatMap((group) =>
        group.items.map((item) => ({ tag: t(group.label), title: menuLabel(item), sub: `#/${item.route}`, route: item.route })),
      ),
      ...extra,
    ],
    [extra, menuLabel, t],
  );
  const shown = filterEntries(entries, query);

  useEffect(() => {
    if (open) {
      opener.current = document.activeElement;
      setQuery("");
      setSelected(0);
      input.current?.focus();
    } else if (opener.current instanceof HTMLElement) {
      opener.current.focus();
      opener.current = null;
    }
  }, [open]);

  if (!open) return null;

  const go = (entry: PaletteEntry | undefined) => {
    if (!entry) return;
    onClose();
    onGo(entry.route);
  };

  const onKey = (event: ReactKeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      onClose();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      setSelected((index) => Math.min(index + 1, Math.max(shown.length - 1, 0)));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setSelected((index) => Math.max(index - 1, 0));
    } else if (event.key === "Enter") {
      event.preventDefault();
      go(shown[selected]);
    }
  };

  return (
    <div
      className="ds-pal-scrim"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="ds-pal-card" role="dialog" aria-modal="true" aria-label={t("Командная палитра")} onKeyDown={onKey}>
        <div className="ds-pal-input">
          <input
            ref={input}
            id="palette-input"
            className="ds-pal-field"
            value={query}
            placeholder={t("Перейти к разделу…")}
            aria-label={t("Перейти к разделу…")}
            autoComplete="off"
            aria-controls="palette-list"
            aria-activedescendant={shown[selected] ? `palette-item-${selected}` : undefined}
            onChange={(event) => {
              setQuery(event.target.value);
              setSelected(0);
            }}
          />
          <kbd className="ds-pal-kbd">Esc</kbd>
        </div>
        <div className="ds-pal-list" id="palette-list" role="listbox" aria-label={t("Результаты")}>
          {shown.length === 0 ? (
            <div className="ds-pal-empty">{t("Ничего не найдено")}</div>
          ) : (
            shown.map((entry, index) => (
              <button
                key={`${entry.tag}-${entry.sub}-${entry.title}`}
                id={`palette-item-${index}`}
                type="button"
                role="option"
                aria-selected={index === selected}
                className={index === selected ? "ds-pal-item ds-pal-sel" : "ds-pal-item"}
                onMouseEnter={() => setSelected(index)}
                onClick={() => go(entry)}
              >
                <span className="ds-pal-text">
                  <b>{entry.title}</b>
                  <small>{entry.sub}</small>
                </span>
                <span className="ds-pal-tag">{entry.tag}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
