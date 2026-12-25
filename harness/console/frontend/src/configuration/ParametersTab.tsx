/* «Параметры» of «Настройки» v4, three columns: the JSON outline of the parameter catalog
   (kernel/configuration_wizard.py: `$.` root keys and `{}` objects, no folders), the fields of the
   selected node with an info button each and the AI chat under them, and the live coloured JSON of
   the node's file with the lines the draft changed. A field, the console recommendation and an
   accepted advice change only the shared draft (configuration/draft.ts); «Применить…» runs the
   confirmed `configuration-apply`. */
import { useEffect, useState } from "react";
import type { CSSProperties, PointerEvent as ReactPointerEvent } from "react";
import { useI18n } from "../i18n";
import type { ConfigName, ConfigurationFacts, JsonObject, WizardParam } from "../ws/projectScreens";
import { AiChat } from "./AiChat";
import { AssignmentPlansEditor, isAssignmentPlansValue } from "./AssignmentPlansEditor";
import { ObjectJsonEditor, isPlainObject } from "./StructuredJsonEditor";
import { JsonCode, JsonValue, NoData, Pill, isStructured } from "./bits";
import { jsonEqual } from "./changes";
import type { ConfigurationDraft } from "./draft";
import { draftValue, fileState, inFileOrder, jsonLines, keyOf, leafOf, outline, servedValue, shown } from "./model";
import type { TreeNode } from "./model";

const SCALAR: ReadonlySet<string> = new Set(["enum", "boolean", "integer", "number", "string"]);
const BROKEN = "Черновик файла не разобран: исправьте JSON на вкладке «Diff и версии».";

function Chevron() {
  return (
    <svg className="ds-cf-chev" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
      <path d="M3 4.5 6 7.5 9 4.5" />
    </svg>
  );
}

function InfoIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="9.5" />
      <path d="M12 16v-4.5" />
      <path d="M12 8h.01" />
    </svg>
  );
}

/** A number as the user types it: the field keeps its own text, so it can be emptied or hold a
    partial "-" while typing; only a whole number at or above the schema minimum reaches the
    draft. A value changed elsewhere (a hint, a reset) replaces the text. */
function NumberField({ param, label, value, onChange }: { param: WizardParam; label: string; value: unknown; onChange: (value: unknown) => void }) {
  const outer = value === undefined ? "" : String(value);
  const [text, setText] = useState(outer);
  useEffect(() => {
    setText((typed) => (typed.trim() !== "" && Number(typed) === value ? typed : outer));
  }, [outer]);
  const parse = (typed: string): number | null => {
    if (typed.trim() === "" || !Number.isFinite(Number(typed))) return null;
    const number = Number(typed);
    if (param.type === "integer" && !Number.isInteger(number)) return null;
    if (param.minimum !== null && param.minimum !== undefined && number < param.minimum) return null;
    if (param.maximum !== null && param.maximum !== undefined && number > param.maximum) return null;
    return number;
  };
  return (
    <input
      className="ds-input ds-cf-ctl ds-cf-ctl-num"
      aria-label={label}
      type="text"
      inputMode={param.type === "integer" ? "numeric" : "decimal"}
      placeholder={param.default === null || param.default === undefined ? "" : String(param.default)}
      aria-invalid={text.trim() !== "" && parse(text) === null ? true : undefined}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        const number = parse(event.target.value);
        if (number !== null) onChange(number);
      }}
    />
  );
}

/** One scalar of a list or a map as the user typed it: a number for `integer` and `number` items,
    the text itself for `string`; null when the text is not such a value. */
function scalarOf(text: string, type: string): string | number | null {
  if (type === "string") return text;
  if (text === "" || !Number.isFinite(Number(text))) return null;
  const number = Number(text);
  return type === "integer" && !Number.isInteger(number) ? null : number;
}

/** A list of scalars as lines, one item per line, or a map of scalars as `key: value` lines. Only
    text that is whole and valid reaches the draft; the field keeps its own text meanwhile. */
function LinesField({ param, label, value, onChange }: { param: WizardParam; label: string; value: unknown; onChange: (value: unknown) => void }) {
  const { t } = useI18n();
  const type = param.item_type ?? "string";
  const map = param.type === "object";
  const lines = (current: unknown): string => {
    if (map) return current !== null && typeof current === "object" && !Array.isArray(current) ? Object.entries(current as JsonObject).map(([key, item]) => `${key}: ${String(item)}`).join("\n") : "";
    return Array.isArray(current) ? current.map(String).join("\n") : "";
  };
  const parse = (text: string): unknown | undefined => {
    const rows = text.split("\n").map((row) => row.trim()).filter((row) => row !== "");
    if (!map) {
      const items = rows.map((row) => scalarOf(row, type));
      return items.some((item) => item === null) ? undefined : items;
    }
    const entries: [string, string | number][] = [];
    for (const row of rows) {
      const cut = row.indexOf(":");
      const item = cut < 1 ? null : scalarOf(row.slice(cut + 1).trim(), type);
      if (item === null) return undefined;
      entries.push([row.slice(0, cut).trim(), item]);
    }
    return Object.fromEntries(entries);
  };
  const outer = value === undefined ? "" : lines(value);
  const [text, setText] = useState(outer);
  useEffect(() => {
    setText((typed) => {
      const parsed = parse(typed);
      return parsed !== undefined && jsonEqual(parsed, value) ? typed : outer;
    });
  }, [outer]);
  const [cardMode, setCardMode] = useState(false);
  const [newItem, setNewItem] = useState("");
  const items = Array.isArray(value) ? value.map(String) : [];
  if (param.type === "array" && cardMode) {
    const updateAt = (index: number, next: string) => {
      const copy = [...items];
      copy[index] = next;
      const parsed = parse(copy.join("\n"));
      if (parsed !== undefined) onChange(parsed);
    };
    const removeAt = (index: number) => {
      const copy = items.filter((_, i) => i !== index);
      const parsed = parse(copy.join("\n"));
      if (parsed !== undefined) onChange(parsed);
    };
    const addItem = () => {
      const trimmed = newItem.trim();
      if (!trimmed) return;
      const parsed = parse([...items, trimmed].join("\n"));
      if (parsed !== undefined) {
        onChange(parsed);
        setNewItem("");
      }
    };
    return (
      <div className="ds-cf-ap-wrap">
        <div className="ds-cf-ap-toolbar">
          <span className="ds-cf-meta">{`${items.length}`}</span>
          <button type="button" className="ds-btn ds-btn-sm" onClick={() => setCardMode(false)}>
            {t("Текст")}
          </button>
        </div>
        <div className="ds-cf-ap-list">
          {items.map((item, index) => (
            <div key={index} className="ds-cf-ap-card ds-cf-kv-card">
              <div className="ds-cf-kv-row">
                <input
                  type="text"
                  className="ds-input ds-cf-ctl ds-cf-ap-model"
                  aria-label={`${label} #${index + 1}`}
                  value={item}
                  onChange={(event) => updateAt(index, event.target.value)}
                />
                <button
                  type="button"
                  className="ds-cf-icon-btn"
                  aria-label={`${t("Удалить")} #${index + 1}`}
                  onClick={() => removeAt(index)}
                >
                  ×
                </button>
              </div>
            </div>
          ))}
        </div>
        <div className="ds-cf-kv-add-one">
          <input
            type="text"
            className="ds-input ds-cf-ctl"
            aria-label={`${label} new item`}
            placeholder="+"
            value={newItem}
            onChange={(event) => setNewItem(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                addItem();
              }
            }}
          />
          <button type="button" className="ds-btn ds-btn-sm" disabled={!newItem.trim()} onClick={addItem}>
            +
          </button>
        </div>
      </div>
    );
  }
  const textarea = (
    <textarea
      className="ds-input ds-cf-ctl ds-cf-ctl-json"
      aria-label={label}
      spellCheck={false}
      rows={Math.min(Math.max(text.split("\n").length, 2), 8)}
      aria-invalid={text.trim() !== "" && parse(text) === undefined ? true : undefined}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        const parsed = parse(event.target.value);
        if (parsed !== undefined) onChange(parsed);
      }}
    />
  );
  if (param.type !== "array") return textarea;
  return (
    <div className="ds-cf-ap-wrap">
      <div className="ds-cf-ap-toolbar">
        <span className="ds-cf-meta">{`${items.length}`}</span>
        <button type="button" className="ds-btn ds-btn-sm" onClick={() => setCardMode(true)}>
          {t("Карточки")}
        </button>
      </div>
      {textarea}
    </div>
  );
}

/** A list, a map or any value that is no scalar: pretty-printed JSON the user edits; only text that
    parses as JSON reaches the draft, and the field keeps its own text meanwhile. */
function JsonField({ label, value, onChange }: { label: string; value: unknown; onChange: (value: unknown) => void }) {
  const outer = value === undefined ? "" : JSON.stringify(value, null, 2);
  const [text, setText] = useState(outer);
  useEffect(() => {
    setText((typed) => {
      try {
        return typed.trim() !== "" && jsonEqual(JSON.parse(typed), value) ? typed : outer;
      } catch {
        return typed;
      }
    });
  }, [outer]);
  const valid = (typed: string) => {
    try {
      JSON.parse(typed);
      return true;
    } catch {
      return false;
    }
  };
  return (
    <textarea
      className="ds-input ds-cf-ctl ds-cf-ctl-json"
      aria-label={label}
      spellCheck={false}
      rows={Math.min(Math.max(text.split("\n").length, 3), 18)}
      aria-invalid={text.trim() !== "" && !valid(text) ? true : undefined}
      value={text}
      onChange={(event) => {
        setText(event.target.value);
        if (valid(event.target.value)) onChange(JSON.parse(event.target.value));
      }}
    />
  );
}

function Control({ param, value, onChange }: { param: WizardParam; value: unknown; onChange: (value: unknown) => void }) {
  const { t } = useI18n();
  const label = t(param.label);
  if (param.type === "enum") {
    return (
      <select className="ds-input ds-cf-ctl" aria-label={label} value={value === undefined ? "" : String(value)} onChange={(event) => onChange(param.choices.find((item) => String(item) === event.target.value))}>
        {value === undefined && <option value="">{param.default === null ? t("не задано") : t("умолч. ({value})", { value: shown(param.default) })}</option>}
        {param.choices.map((choice) => (
          <option key={String(choice)} value={String(choice)}>
            {String(choice)}
          </option>
        ))}
      </select>
    );
  }
  if (param.type === "boolean") {
    const on = value === true;
    return (
      <button type="button" className="ds-cf-switch" role="switch" aria-label={`${label}: ${on ? "true" : "false"}`} aria-checked={on} onClick={() => onChange(!on)}>
        <i className={on ? "ds-dot ds-dot-ok" : "ds-dot"} aria-hidden="true" />
        {on ? "true" : "false"}
      </button>
    );
  }
  if (param.type === "integer" || param.type === "number") return <NumberField param={param} label={label} value={value} onChange={onChange} />;
  if (param.path.length === 1 && param.path[0] === "assignment_plans" && isAssignmentPlansValue(value)) {
    return (
      <AssignmentPlansEditor
        value={value}
        onChange={onChange}
        renderRaw={() => <JsonField label={label} value={value} onChange={onChange} />}
      />
    );
  }
  if (param.type === "object" && isPlainObject(value)) {
    return (
      <ObjectJsonEditor
        label={label}
        value={value}
        onChange={onChange}
        renderRaw={() => (
          param.item_type
            ? <LinesField param={param} label={label} value={value} onChange={onChange} />
            : <JsonField label={label} value={value} onChange={onChange} />
        )}
      />
    );
  }
  if ((param.type === "array" || param.type === "object") && param.item_type) return <LinesField param={param} label={label} value={value} onChange={onChange} />;
  if (param.type === "array" || param.type === "object" || param.type === "json") return <JsonField label={label} value={value} onChange={onChange} />;
  return (
    <input
      className="ds-input ds-cf-ctl ds-cf-ctl-text"
      aria-label={label}
      type="text"
      placeholder={param.default === null ? "" : shown(param.default)}
      value={value === undefined ? "" : String(value)}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

function ParamRow({ facts, draft, param, active, info, onSelect, onInfo, onSet }: {
  facts: ConfigurationFacts;
  draft: ConfigurationDraft;
  param: WizardParam;
  active: boolean;
  info: boolean;
  onSelect: () => void;
  onInfo: () => void;
  onSet: (value: unknown) => void;
}) {
  const { t } = useI18n();
  const value = draftValue(facts, draft, param);
  const dirty = !jsonEqual(value, servedValue(facts, param));
  const recommendation = param.recommendation ?? null;
  const limits = param.choices.length > 0 ? `${t("варианты:")} ${param.choices.map(String).join(" | ")}` : param.minimum !== null ? `min ≥ ${param.minimum}` : null;
  const leaf = t(param.label).endsWith(leafOf(param)) ? "" : leafOf(param);
  const defaultNote =
    param.default === null
      ? ""
      : `${t("умолч")}: ${isStructured(param.default) ? (Array.isArray(param.default) ? `[${param.default.length}]` : "{…}") : shown(param.default)}`;
  const subtitle = [leaf, defaultNote].filter(Boolean).join(" · ");
  return (
    <div className="ds-cf-param" data-param={keyOf(param)} data-json={!SCALAR.has(param.type) || undefined} data-active={active || undefined} data-dirty={dirty || undefined} onClick={onSelect}>
      <div className="ds-cf-param-main">
        <span className="ds-cf-param-meta">
          <span className="ds-cf-param-top">
            <b>{t(param.label)}</b>
            <button
              type="button"
              className="ds-cf-info"
              aria-expanded={info}
              aria-label={t("Справка: {label}", { label: t(param.label) })}
              title={param.description}
              onClick={(event) => {
                event.stopPropagation();
                onInfo();
              }}
            >
              <InfoIcon />
            </button>
            {dirty && <Pill tone="warn" dot={false}>{t("изменено")}</Pill>}
          </span>
          {subtitle ? <small>{subtitle}</small> : null}
        </span>
        <span onClick={(event) => event.stopPropagation()}>
          <Control param={param} value={value} onChange={onSet} />
        </span>
      </div>
      {info && (
        <div className="ds-cf-param-info" onClick={(event) => event.stopPropagation()}>
          <span>{param.description || t("Схема не описывает параметр.")}</span>
          <span className="ds-cf-param-facts">
            <span>{`$.${param.path.join(".")}`}</span>
            <span>{`${t("тип")}: ${param.type}`}</span>
            {limits && <span>{limits}</span>}
            {isStructured(servedValue(facts, param)) ? null : <span>{`${t("сейчас в файле")}: ${shown(servedValue(facts, param))}`}</span>}
          </span>
          {isStructured(servedValue(facts, param)) && (
            <span className="ds-cf-param-json">
              <span>{t("сейчас в файле")}:</span>
              <JsonValue value={servedValue(facts, param)} label={`${t("сейчас в файле")}: ${param.path.join(".")}`} />
            </span>
          )}
          <span className="ds-cf-param-rec" id={`configuration-recommendation-${keyOf(param)}`}>
            <span>
              {t("Рекомендация консоли:")} {recommendation ? (isStructured(recommendation.value) ? null : <code>{shown(recommendation.value)}</code>) : t("нет рекомендации")}
              {recommendation?.reason ? ` — ${recommendation.reason}` : ""}
            </span>
            <span className="ds-cf-actions">
              <button type="button" className="ds-btn ds-btn-sm" disabled={!recommendation} onClick={() => recommendation && onSet(recommendation.value)}>
                {t("Принять рекомендацию")}
              </button>
              {param.default !== null && (
                <button type="button" className="ds-btn ds-btn-sm" onClick={() => onSet(param.default)}>
                  {t("По умолчанию")}
                </button>
              )}
            </span>
          </span>
        </div>
      )}
    </div>
  );
}

export function ParametersTab({ facts, draft, selected, onSelect, blocked, onApply }: {
  facts: ConfigurationFacts;
  draft: ConfigurationDraft;
  /** The key of the selected parameter; null selects the first. */
  selected: string | null;
  onSelect: (key: string) => void;
  /** Why no write can start (no schema, a pending write, a broken draft), or null. */
  blocked: string | null;
  onApply: () => void;
}) {
  const { t } = useI18n();
  const params = facts.wizard ?? [];
  const tree = outline(params);
  const [folded, setFolded] = useState<ReadonlySet<ConfigName>>(new Set());
  const [info, setInfo] = useState<string | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const readSize = (key: string, fallback: number, min: number, max: number) => {
    try {
      const saved = Number(window.localStorage.getItem(key));
      return Number.isFinite(saved) && saved >= min && saved <= max ? saved : fallback;
    } catch {
      return fallback;
    }
  };
  const saveSize = (key: string, value: number) => {
    try {
      window.localStorage.setItem(key, String(value));
    } catch {
      // Ignore storage errors in private/restricted browsers.
    }
  };
  const [chatHeight, setChatHeight] = useState<number>(() => readSize("harness-console.cf.chatHeight", 248, 120, 640));
  const [treeWidth, setTreeWidth] = useState<number>(() => readSize("harness-console.cf.treeWidth", 228, 160, 420));
  const [liveWidth, setLiveWidth] = useState<number>(() => readSize("harness-console.cf.liveWidth", 392, 260, 680));
  const startResize = (
    event: ReactPointerEvent<HTMLDivElement>,
    axis: "x" | "y",
    startValue: number,
    min: number,
    max: number,
    sign: 1 | -1,
    storageKey: string,
    apply: (next: number) => void,
  ) => {
    event.preventDefault();
    const startPos = axis === "x" ? event.clientX : event.clientY;
    const onMove = (moveEvent: PointerEvent) => {
      const pos = axis === "x" ? moveEvent.clientX : moveEvent.clientY;
      const next = Math.max(min, Math.min(max, Math.round(startValue + sign * (pos - startPos))));
      apply(next);
      saveSize(storageKey, next);
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };
  if (params.length === 0) {
    return (
      <section className="ds-panel ds-cf-island" id="configuration-wizard">
        <p className="ds-cf-empty">
          <NoData why={t("Каталог параметров не получен")} /> · {t("Каталог параметров не получен: схема конфигурации не установлена или сервер старее консоли.")}
        </p>
      </section>
    );
  }
  const param = params.find((item) => keyOf(item) === selected) ?? params[0]!;
  const nodes = tree.flatMap((item) => item.nodes);
  const node: TreeNode = nodes.find((item) => item.params.includes(param)) ?? nodes[0]!;
  const file = node.file;
  const fileChanges = draft.changes.filter((change) => change.file === file).length;
  const answered = params.filter((item) => draftValue(facts, draft, item) !== undefined).length;
  const broken = draft.document(file) === null;
  const set = (item: WizardParam) => (value: unknown) => {
    onSelect(keyOf(item));
    const taken = draft.setValue(item.file, item.path, value);
    setRefused(taken ? null : keyOf(item));
    return taken;
  };
  const dirtyOf = (item: WizardParam) => !jsonEqual(draftValue(facts, draft, item), servedValue(facts, item));
  const document = draft.document(file);
  const [word, tone] = fileState(facts, file);
  const splitStyle = {
    "--ds-cf-tree-w": `${treeWidth}px`,
    "--ds-cf-live-w": `${liveWidth}px`,
  } as CSSProperties;
  return (
    <div className="ds-cf-split ds-cf-split-params" id="configuration-wizard" style={splitStyle}>
      <section className="ds-panel ds-cf-island" id="configuration-tree" aria-labelledby="configuration-tree-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="configuration-tree-title">{t("JSON-структура")}</h2>
          <span className="ds-cf-meta">{`${answered}/${params.length}`}</span>
        </div>
        <div className="ds-cf-tree" data-scroll="list" role="tree" aria-label={t("JSON-структура")}>
          {tree.map(({ file: name, nodes: children }) => {
            const open = !folded.has(name);
            const exists = facts.files[name].exists;
            const fileDirty = params.some((item) => item.file === name && dirtyOf(item));
            return (
              <div key={name} role="none">
                <button
                  type="button"
                  className="ds-cf-t-row ds-cf-t-file"
                  role="treeitem"
                  aria-expanded={open}
                  onClick={() => setFolded((old) => {
                    const next = new Set(old);
                    if (next.has(name)) next.delete(name);
                    else next.add(name);
                    return next;
                  })}
                >
                  <Chevron />
                  <span className="ds-cf-tok" data-kind="doc" data-tone={exists ? undefined : "warn"}>{"{}"}</span>
                  <span className="ds-cf-t-label">{name}</span>
                  <span className="ds-cf-t-count">
                    {fileDirty && <i className="ds-dot ds-dot-warn" aria-hidden="true" />}
                    <Pill tone={facts.files[name].error ? "err" : exists ? "ok" : "warn"} dot={false}>{facts.files[name].error ? t("ошибка") : exists ? "valid" : t("умолч.")}</Pill>
                  </span>
                </button>
                {open && children.map((child, index) => (
                  <button
                    type="button"
                    key={child.id}
                    className="ds-cf-t-row ds-cf-t-node"
                    role="treeitem"
                    data-last={index === children.length - 1 || undefined}
                    aria-selected={child.id === node.id}
                    onClick={() => onSelect(keyOf(child.params[0]!))}
                  >
                    <span className="ds-cf-t-guide" aria-hidden="true" />
                    <span className="ds-cf-tok" data-kind={child.kind}>{child.kind === "root" ? "$." : "{}"}</span>
                    <span className="ds-cf-t-label ds-cf-mono">{child.kind === "root" ? t(child.label) : child.label}</span>
                    <span className="ds-cf-t-count">
                      {child.params.some(dirtyOf) && <i className="ds-dot ds-dot-warn" aria-hidden="true" />}
                      {`{${child.params.length}}`}
                    </span>
                  </button>
                ))}
              </div>
            );
          })}
        </div>
        <div className="ds-cf-progress">
          <span className="ds-cf-foot-head">
            <span className="ds-cf-muted">{t("Задано явно")}</span>
            <b className="ds-cf-mono">{t("{done} из {total}", { done: answered, total: params.length })}</b>
          </span>
          <span className="ds-cf-bar" aria-hidden="true"><i style={{ width: `${Math.round((answered / params.length) * 100)}%` }} /></span>
        </div>
      </section>

      <div
        className="ds-cf-resizer-x"
        role="separator"
        aria-orientation="vertical"
        aria-label={t("Изменить ширину дерева JSON-структуры")}
        title={t("Потяните, чтобы изменить размер блоков")}
        onPointerDown={(event) => startResize(event, "x", treeWidth, 160, 420, 1, "harness-console.cf.treeWidth", setTreeWidth)}
      />

      <div className="ds-cf-stack ds-cf-stack-params">
        <section className="ds-panel ds-cf-island ds-cf-fields" id="configuration-fields" aria-labelledby="configuration-fields-title">
          <div className="ds-cf-head ds-cf-head-nowrap">
            <div className="ds-cf-head-main">
              <h2 className="ds-cf-title ds-cf-mono-title" id="configuration-fields-title">{node.path}</h2>
              <span className="ds-chip">{node.params.length}</span>
            </div>
            {dirtyOf(param) ? (
              <button type="button" className="ds-btn ds-btn-sm" onClick={() => draft.revert(param.file, param.path)}>
                {t("Сбросить")}
              </button>
            ) : null}
          </div>
          <div className="ds-cf-params" data-scroll="list">
            {inFileOrder(facts, node.params).map((item) => (
              <ParamRow
                key={keyOf(item)}
                facts={facts}
                draft={draft}
                param={item}
                active={item === param}
                info={info === keyOf(item)}
                onSelect={() => onSelect(keyOf(item))}
                onInfo={() => setInfo(info === keyOf(item) ? null : keyOf(item))}
                onSet={set(item)}
              />
            ))}
          </div>
          {(broken || refused === keyOf(param)) && (
            <p className="ds-alert ds-alert-err" role="alert">
              {t(BROKEN)}
            </p>
          )}
        </section>
        <div
          className="ds-cf-resizer-y"
          role="separator"
          aria-orientation="horizontal"
          aria-label={t("Изменить высоту ИИ-чата")}
          title={t("Потяните, чтобы изменить размер блоков")}
          onPointerDown={(event) => startResize(event, "y", chatHeight, 120, 640, -1, "harness-console.cf.chatHeight", setChatHeight)}
        />
        <div className="ds-cf-chat-host" style={{ flexBasis: `${chatHeight}px` }}>
          <AiChat param={param} refusal={broken ? t(BROKEN) : null} onAccept={set(param)} />
        </div>
      </div>

      <div
        className="ds-cf-resizer-x"
        role="separator"
        aria-orientation="vertical"
        aria-label={t("Изменить ширину предпросмотра JSON")}
        title={t("Потяните, чтобы изменить размер блоков")}
        onPointerDown={(event) => startResize(event, "x", liveWidth, 260, 680, -1, "harness-console.cf.liveWidth", setLiveWidth)}
      />

      <section className="ds-panel ds-cf-island" id="configuration-live" aria-labelledby="configuration-live-title">
        <div className="ds-cf-head ds-cf-head-nowrap">
          <div className="ds-cf-head-main">
            <h2 className="ds-cf-title ds-cf-mono-title" id="configuration-live-title">{file}</h2>
            <Pill tone={tone} dot={false}>{t(word)}</Pill>
          </div>
          <Pill tone={fileChanges ? "warn" : "ok"}>{fileChanges ? t("{count} прав.", { count: fileChanges }) : t("синхр.")}</Pill>
        </div>
        {document === null ? (
          <p className="ds-alert ds-alert-err" role="alert">{t(draft.error(file) ?? BROKEN)}</p>
        ) : (
          <JsonCode lines={jsonLines(document, facts.files[file].document)} label={file} focus={leafOf(param)} id="configuration-live-json" />
        )}
        <div className="ds-cf-actions-row">
          <span className="ds-cf-meta">{draft.changes.length ? t("Черновик: {count} прав.", { count: draft.changes.length }) : t("Изменения видны сразу")}</span>
          <span className="ds-cf-actions">
            {draft.changes.length > 0 && (
              <button type="button" className="ds-btn ds-btn-sm" onClick={draft.reset}>
                {t("Сброс")}
              </button>
            )}
            <button type="button" className="ds-btn ds-btn-sm ds-btn-primary" data-run="configuration-apply" disabled={blocked !== null || draft.changes.length === 0} title={blocked ?? undefined} onClick={onApply}>
              {t("Применить…")}
            </button>
          </span>
        </div>
      </section>
    </div>
  );
}
