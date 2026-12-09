/* Small pieces of «Настройки» v4: a status pill whose word carries the state, a copy button for
   a command (the browser only copies, it runs nothing) and the coloured JSON of a document with
   the lines a draft changed. */
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { jsonLines } from "./model";
import type { JsonLine, Tone } from "./model";

export function Pill({ tone, children, dot = true, id }: { tone: Tone; children: ReactNode; dot?: boolean; id?: string }) {
  return (
    <span className="ds-cf-pill" data-tone={tone} id={id}>
      {dot && <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />}
      {children}
    </span>
  );
}

/** Why a fact is missing, as a muted word with the reason on hover. */
export function NoData({ why }: { why: string }) {
  const { t } = useI18n();
  return (
    <span className="ds-cf-none" title={why}>
      {t("нет данных")}
    </span>
  );
}

export function CopyButton({ text }: { text: string }) {
  const { t } = useI18n();
  const [state, setState] = useState<"idle" | "copied" | "manual">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  const settle = (next: "copied" | "manual") => {
    setState(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 1500);
  };
  const copy = () => {
    if (!navigator.clipboard) return settle("manual");
    navigator.clipboard.writeText(text).then(() => settle("copied"), () => settle("manual"));
  };
  return (
    <button type="button" className="ds-cf-cmd" data-copy={text} onClick={copy} title={t("Скопировать команду")}>
      {state === "copied" ? t("Скопировано ✓") : state === "manual" ? t("Нажмите Ctrl+C") : text}
    </button>
  );
}

/** One line of pretty JSON split into its indent, key, value and punctuation for colouring. */
function Highlighted({ text }: { text: string }) {
  const match = /^(\s*)(?:("(?:[^"\\]|\\.)*")(:\s?))?(.*?)(,?)$/.exec(text);
  if (!match) return <>{text}</>;
  const [, indent, key, colon, value = "", comma] = match;
  const kind = value.startsWith('"') ? "str" : /^(true|false|null)$/.test(value) ? "bool" : /^-?\d/.test(value) ? "num" : "punct";
  return (
    <>
      {indent}
      {key && <span className="ds-cf-j-key">{key}</span>}
      {colon && <span className="ds-cf-j-punct">{colon}</span>}
      {value && <span className={`ds-cf-j-${kind}`}>{value}</span>}
      {comma && <span className="ds-cf-j-punct">{comma}</span>}
    </>
  );
}

/** The coloured lines of a document; a changed line is marked, the `focus` key is outlined. */
export function JsonCode({ lines, label, focus, id }: { lines: readonly JsonLine[]; label: string; focus?: string | null; id?: string }) {
  return (
    <div className="ds-cf-code" id={id} data-scroll="text" role="region" tabIndex={0} aria-label={label}>
      {lines.map((line, index) => (
        <div className="ds-cf-j-row" key={index} data-changed={line.changed || undefined} data-focus={(focus != null && line.key === focus) || undefined}>
          <span className="ds-cf-j-ln" aria-hidden="true">{index + 1}</span>
          <span className="ds-cf-j-code">
            <Highlighted text={line.text} />
          </span>
        </div>
      ))}
    </div>
  );
}

/** A list or a map as coloured, indented JSON lines; any other value as one line of code. */
export function JsonValue({ value, label }: { value: unknown; label: string }) {
  if (value !== null && typeof value === "object") return <JsonCode lines={jsonLines(value)} label={label} />;
  return <code>{typeof value === "string" ? value : JSON.stringify(value)}</code>;
}

/** Whether `value` is a list or a map, which `JsonValue` prints over several lines. */
export const isStructured = (value: unknown): boolean => value !== null && typeof value === "object";
