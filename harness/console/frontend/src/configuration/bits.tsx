/* Small pieces of «Настройки» v4: a status pill whose word carries the state, a copy button for
   a command (the browser only copies, it runs nothing) and the coloured JSON of a document with
   the lines a draft changed. */
import type { CSSProperties, ReactNode } from "react";
import { useCopyFeedback } from "../hooks/useCopyFeedback";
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
  const { state, copy } = useCopyFeedback(text);
  return (
    <button type="button" className="ds-cf-cmd" data-copy={text} onClick={copy} title={t("Скопировать команду")}>
      {state === "copied" ? t("Скопировано ✓") : state === "manual" ? t("Нажмите Ctrl+C") : text}
    </button>
  );
}

interface LineParts {
  indent: string;
  name: string;
  colon: string;
  value: string;
  comma: string;
}

/** One line of pretty JSON split into its indent, key, value and punctuation for colouring. */
function lineParts(text: string): LineParts {
  const [, indent = "", name = "", colon = "", value = text, comma = ""] =
    /^(\s*)(?:("(?:[^"\\]|\\.)*")(:\s?))?(.*?)(,?)$/.exec(text) ?? [];
  return { indent, name, colon, value, comma };
}

function Highlighted({ parts: { indent, name, colon, value, comma }, text = false }: { parts: LineParts; text?: boolean }) {
  const kind =
    text || value.startsWith('"') ? "str" : /^(true|false|null)$/.test(value) ? "bool" : /^-?\d/.test(value) ? "num" : "punct";
  return (
    <>
      {indent}
      {name && <span className="ds-cf-j-key">{name}</span>}
      {colon && <span className="ds-cf-j-punct">{colon}</span>}
      {value && <span className={`ds-cf-j-${kind}`}>{value}</span>}
      {comma && <span className="ds-cf-j-punct">{comma}</span>}
    </>
  );
}

/** A line whose string value holds line breaks as the lines it prints: each break starts a line one
    step deeper instead of an escaped `\n`, and the indent those lines share is dropped. */
function printedLines(parts: LineParts): LineParts[] {
  if (!parts.value.startsWith('"')) return [parts];
  const [first = "", ...rest] = (JSON.parse(parts.value) as string).split(/\r?\n/).map((line) => JSON.stringify(line).slice(1, -1));
  if (rest.length === 0) return [parts];
  const shared = Math.min(...rest.filter((line) => line.trim()).map((line) => line.search(/\S/)));
  return [
    { ...parts, value: `"${first}`, comma: "" },
    ...rest.map((line, index) => {
      const own = line.slice(shared);
      const value = own.trimStart();
      const last = index === rest.length - 1;
      return {
        indent: `${parts.indent}  ${own.slice(0, own.length - value.length)}`,
        name: "",
        colon: "",
        value: last ? `${value}"` : value,
        comma: last ? parts.comma : "",
      };
    }),
  ];
}

/** `value` as coloured JSON without line numbers, for a `pre`: a long line wraps under its own start. */
export function JsonText({ value }: { value: unknown }) {
  return jsonLines(value).map((line, index) =>
    printedLines(lineParts(line.text)).map((parts, part) => (
      <span className="ds-cf-j-line" key={`${index}.${part}`} style={{ "--ds-cf-indent": `${parts.indent.length + 2}ch` } as CSSProperties}>
        <Highlighted parts={parts} text={part > 0} />
      </span>
    )),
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
            <Highlighted parts={lineParts(line.text)} />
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
