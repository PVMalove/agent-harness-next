/* One row of the «Логи» list: a Warning, Error or Fatal entry as a ringed key node, any other entry
   as a compact step of the rail. The row names the Saga step, shortens the correlation id (the full
   one is in its title), copies the plain line and unfolds `properties` and `exception`. */
import { memo } from "react";
import { JsonText } from "../configuration/bits";
import { useCopyFeedback } from "../hooks/useCopyFeedback";
import { useI18n } from "../i18n";
import { Icon } from "../icons";
import {
  LOG_LEVEL_META,
  compactLogTime,
  entryRole,
  extractException,
  normalizeRoleKey,
  plainLogLine,
  shortId,
  shortSource,
  stageName,
  stripAnsi,
} from "../ws/logs";
import type { LogEntryPayload } from "../ws/logs";

const COPY_MARK = { idle: <Icon name="copy" className="ds-ic-xs" />, copied: "✔", manual: "✖" } as const;

export interface LogRowProps {
  entry: LogEntryPayload;
  open: boolean;
  onToggle: (seq: number) => void;
  onCorrelation: (correlationId: string) => void;
}

export const LogRow = memo(function LogRow({ entry, open, onToggle, onCorrelation }: LogRowProps) {
  const { t } = useI18n();
  const copy = useCopyFeedback(plainLogLine(entry));
  const meta = LOG_LEVEL_META[entry.level];
  const role = entryRole(entry);
  const step = stageName(entry);
  const source = stripAnsi(entry.source_context || entry.source);
  const exception = extractException(entry);
  const hasProperties = Object.keys(entry.properties).length > 0;
  const keyEvent = entry.level === "Warning" || entry.level === "Error" || entry.level === "Fatal";
  const copyLabel =
    copy.state === "copied" ? t("Скопировано") : copy.state === "manual" ? t("Не удалось скопировать") : t("Копировать строку");

  return (
    <article
      className={`ds-orch-log-row${keyEvent ? " ds-orch-log-key" : " ds-orch-log-sub"}${meta.bold ? " ds-orch-log-bold" : ""}`}
      data-seq={entry.seq}
      data-level={entry.level}
      data-key={keyEvent ? "true" : "false"}
    >
      {keyEvent ? (
        <span className="ds-orch-vnode" data-tone={meta.tone} aria-hidden="true">
          {meta.glyph}
        </span>
      ) : (
        <span className="ds-orch-pin" data-tone={meta.tone} aria-hidden="true" />
      )}

      <div className="ds-orch-log-content">
        <div className="ds-orch-log-main">
          <time className="ds-orch-log-time ds-orch-mono ds-orch-faint" dateTime={entry.timestamp} title={entry.timestamp}>
            {compactLogTime(entry.timestamp)}
          </time>
          <span className="ds-orch-log-lvl ds-orch-mono" data-tone={meta.tone} data-bold={meta.bold ? "true" : "false"} title={entry.level}>
            {!keyEvent && <span aria-hidden="true">{meta.glyph} </span>}
            {meta.short}
          </span>
          {role && (
            <span className="ds-orch-log-role ds-orch-mono" data-role={normalizeRoleKey(role) ?? "unknown"}>
              {role}
            </span>
          )}
          <span className="ds-orch-log-src ds-orch-mono ds-orch-faint" title={source}>
            {shortSource(source)}
          </span>
          <span className="ds-orch-log-msg">
            {stripAnsi(entry.message)}
            {step && (
              <span className="ds-orch-log-step ds-orch-mono" title={entry.step_id ?? step}>
                {shortId(step)}
              </span>
            )}
          </span>
          <span className="ds-orch-log-row-actions">
            {entry.correlation_id && (
              <button
                type="button"
                className="ds-orch-log-act ds-orch-mono"
                data-correlation-id={entry.correlation_id}
                title={`${t("Фильтр по correlation_id")}: ${entry.correlation_id}`}
                onClick={() => onCorrelation(entry.correlation_id ?? "")}
              >
                {`corr=${shortId(entry.correlation_id)}`}
              </button>
            )}
            <button type="button" className="ds-orch-log-act ds-orch-log-copy" data-copy={copy.state} aria-label={copyLabel} title={copyLabel} onClick={copy.copy}>
              {COPY_MARK[copy.state]}
            </button>
            {(hasProperties || exception !== null) && (
              <button type="button" className="ds-orch-log-act" aria-expanded={open} onClick={() => onToggle(entry.seq)}>
                JSON
              </button>
            )}
          </span>
        </div>
        {open && (
          <div className="ds-orch-log-detail">
            {hasProperties && <pre className="ds-orch-log-pre ds-orch-mono"><JsonText value={entry.properties} /></pre>}
            {exception && <pre className="ds-orch-log-pre ds-orch-log-exc ds-orch-mono">{exception}</pre>}
          </div>
        )}
      </div>
    </article>
  );
});
