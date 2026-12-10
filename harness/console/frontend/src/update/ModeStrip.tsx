/* The top island of Update (design v4 R3, variant 3): the versions with the drift and store pills,
   the CLI line of the chosen mode with «Обновить», and the three modes as radio cards in one row.
   «Обновить» never runs anything itself: the route opens the confirmation of the CommandPanel. */
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { MODES, MODE_CARDS } from "./format";
import type { Dot, UpdateMode } from "./format";

export interface StripPill {
  dot: Dot;
  text: string;
}

export function ModeStrip({
  title,
  pills,
  command,
  reason,
  mode,
  onMode,
  onRun,
  lastRun,
}: {
  title: ReactNode;
  pills: readonly StripPill[];
  command: string;
  /** Why «Обновить» is unavailable, or null. */
  reason: string | null;
  mode: UpdateMode;
  onMode: (mode: UpdateMode) => void;
  onRun: () => void;
  /** The newest update job of this console, when there is one. */
  lastRun?: ReactNode;
}) {
  const { t } = useI18n();
  return (
    <section className="ds-panel ds-upd-strip" id="update-modes-card" aria-label={t("Режим обновления")}>
      <div className="ds-upd-strip-head">
        <h2 className="ds-upd-strip-title" id="update-versions">
          {title}
          {pills.map((pill) => (
            <span className="ds-upd-pill" key={pill.text}>
              <i className={`ds-dot ds-dot-${pill.dot}`} aria-hidden="true" />
              {pill.text}
            </span>
          ))}
        </h2>
        <div className="ds-upd-strip-run">
          {lastRun}
          {reason && (
            <span className="ds-upd-reason" id="update-run-reason">
              {t(reason)}
            </span>
          )}
          <code className="ds-upd-cmd" id="update-plan-command">
            {command}
          </code>
          <button
            id="update-run"
            className="ds-btn ds-btn-primary"
            type="button"
            disabled={reason !== null}
            aria-describedby={reason ? "update-run-reason" : undefined}
            onClick={onRun}
          >
            {t("Обновить")}
          </button>
        </div>
      </div>
      <div className="ds-upd-modes" role="radiogroup" aria-label={t("Режим обновления")}>
        {MODES.map(([key, label]) => {
          const [description, tag, dot] = MODE_CARDS[key];
          return (
            <label key={key} className="ds-upd-mode" data-on={key === mode} data-mode={key}>
              <input className="ds-sr" type="radio" name="update-mode" checked={key === mode} onChange={() => onMode(key)} aria-label={t(label)} />
              <span className="ds-upd-radio" aria-hidden="true" />
              <span className="ds-upd-mode-body">
                <span className="ds-upd-mode-top">
                  <b>{t(label)}</b>
                  <span className="ds-upd-pill">
                    <i className={`ds-dot ds-dot-${dot}`} aria-hidden="true" />
                    {t(tag)}
                  </span>
                </span>
                <small>{t(description)}</small>
              </span>
            </label>
          );
        })}
      </div>
    </section>
  );
}
