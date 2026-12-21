/* Uniform visual editors for structured object JSON fields (matching AssignmentPlansEditor). */
import { useState } from "react";
import { useI18n } from "../i18n";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return isRecord(value);
}

const summarizeEntry = (value: Record<string, unknown>): string => {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(value)) {
    if (v === null || v === undefined || v === "") continue;
    if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") {
      parts.push(`${k}: ${String(v)}`);
    } else if (Array.isArray(v)) {
      parts.push(`${k}: [${v.length}]`);
    } else if (isRecord(v)) {
      parts.push(`${k}: {${Object.keys(v).length}}`);
    }
    if (parts.length >= 3) break;
  }
  return parts.join(" · ") || "—";
};

function ScalarControl({
  ariaLabel,
  value,
  onChange,
}: {
  ariaLabel: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  if (typeof value === "boolean") {
    return (
      <button
        type="button"
        className="ds-cf-switch"
        role="switch"
        aria-label={`${ariaLabel}: ${value ? "true" : "false"}`}
        aria-checked={value}
        onClick={() => onChange(!value)}
      >
        <i className={value ? "ds-dot ds-dot-ok" : "ds-dot"} aria-hidden="true" />
        {value ? "true" : "false"}
      </button>
    );
  }
  if (typeof value === "number") {
    return (
      <input
        type="number"
        className="ds-input ds-cf-ctl ds-cf-ctl-num"
        aria-label={ariaLabel}
        value={String(value)}
        onChange={(event) => {
          const parsed = Number(event.target.value);
          if (event.target.value !== "" && Number.isFinite(parsed)) onChange(parsed);
        }}
      />
    );
  }
  if (Array.isArray(value) && value.every((item) => typeof item === "string" || typeof item === "number")) {
    return (
      <input
        type="text"
        className="ds-input ds-cf-ctl ds-cf-ap-model"
        aria-label={ariaLabel}
        value={value.map(String).join(", ")}
        placeholder="a, b, c"
        onChange={(event) =>
          onChange(
            event.target.value
              .split(",")
              .map((part) => part.trim())
              .filter(Boolean),
          )
        }
      />
    );
  }
  if (isRecord(value)) {
    return (
      <span className="ds-cf-meta">{`{${Object.keys(value).length}}`}</span>
    );
  }
  return (
    <input
      type="text"
      className="ds-input ds-cf-ctl ds-cf-kv-input"
      aria-label={ariaLabel}
      value={value === null || value === undefined ? "" : String(value)}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

/** Visual card editor for any object JSON setting (flat key-value maps like `extensions`
    and nested object maps like `provider_profiles`), with a raw JSON toggle. */
export function ObjectJsonEditor({
  label,
  value,
  onChange,
  renderRaw,
}: {
  label: string;
  value: Record<string, unknown>;
  onChange: (next: Record<string, unknown>) => void;
  renderRaw: () => React.ReactNode;
}) {
  const { t } = useI18n();
  const [rawMode, setRawMode] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [newKey, setNewKey] = useState("");
  const [newVal, setNewVal] = useState("");

  if (rawMode) {
    return (
      <div className="ds-cf-ap-wrap">
        <div className="ds-cf-ap-toolbar">
          <span className="ds-cf-meta">{t("Полей: {count}", { count: Object.keys(value).length })}</span>
          <button
            type="button"
            className="ds-btn ds-btn-sm"
            onClick={() => setRawMode(false)}
          >
            {t("Визуальный режим")}
          </button>
        </div>
        {renderRaw()}
      </div>
    );
  }

  const keys = Object.keys(value);
  const nestedCards = keys.length > 0 && keys.every((k) => isRecord(value[k]));

  const updateKey = (key: string, nextVal: unknown) => {
    onChange({ ...value, [key]: nextVal });
  };

  const removeKey = (key: string) => {
    const next = { ...value };
    delete next[key];
    onChange(next);
  };

  const addKey = () => {
    const trimmed = newKey.trim();
    if (!trimmed || Object.prototype.hasOwnProperty.call(value, trimmed)) return;
    onChange({ ...value, [trimmed]: newVal });
    setNewKey("");
    setNewVal("");
  };

  return (
    <div className="ds-cf-ap-wrap" data-object-editor={label}>
      <div className="ds-cf-ap-toolbar">
        <span className="ds-cf-meta">{t("Полей: {count}", { count: keys.length })}</span>
        <button
          type="button"
          className="ds-btn ds-btn-sm"
          onClick={() => setRawMode(true)}
        >
          JSON
        </button>
      </div>
      <div className="ds-cf-ap-list">
        {nestedCards
          ? keys.map((key) => {
              const entry = value[key] as Record<string, unknown>;
              const isOpen = expanded === key;
              const subKeys = Object.keys(entry);
              return (
                <div key={key} className="ds-cf-ap-card" data-entry={key} data-open={isOpen || undefined}>
                  <div className="ds-cf-ap-head">
                    <button
                      type="button"
                      className="ds-cf-ap-toggle"
                      aria-expanded={isOpen}
                      onClick={() => setExpanded(isOpen ? null : key)}
                    >
                      <span className="ds-cf-ap-chev" aria-hidden="true">▸</span>
                      <span className="ds-cf-ap-toggle-text">
                        <b className="ds-cf-mono">{key}</b>
                        <span className="ds-cf-meta">{summarizeEntry(entry)}</span>
                      </span>
                    </button>
                    <button
                      type="button"
                      className="ds-cf-icon-btn"
                      aria-label={`${t("Удалить")} ${key}`}
                      title={t("Удалить")}
                      onClick={() => removeKey(key)}
                    >
                      ×
                    </button>
                  </div>
                  {isOpen && (
                    <div className="ds-cf-ap-runtimes">
                      {subKeys.map((subKey) => (
                        <div key={subKey} className="ds-cf-kv-row">
                          <span className="ds-cf-mono ds-cf-kv-key">{subKey}</span>
                          <ScalarControl
                            ariaLabel={`${label} ${key}.${subKey}`}
                            value={entry[subKey]}
                            onChange={(nextSub) =>
                              updateKey(key, { ...entry, [subKey]: nextSub })
                            }
                          />
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          : keys.map((key) => (
              <div key={key} className="ds-cf-ap-card ds-cf-kv-card" data-entry={key}>
                <div className="ds-cf-kv-row">
                  <span className="ds-cf-mono ds-cf-kv-key">{key}</span>
                  <div className="ds-cf-kv-actions">
                    <ScalarControl
                      ariaLabel={`${label} ${key}`}
                      value={value[key]}
                      onChange={(nextVal) => updateKey(key, nextVal)}
                    />
                    <button
                      type="button"
                      className="ds-cf-icon-btn"
                      aria-label={`${t("Удалить")} ${key}`}
                      title={t("Удалить")}
                      onClick={() => removeKey(key)}
                    >
                      ×
                    </button>
                  </div>
                </div>
              </div>
            ))}
      </div>
      {!nestedCards && (
        <div className="ds-cf-kv-add">
          <input
            type="text"
            className="ds-input ds-cf-ctl"
            aria-label={`${label} new key`}
            placeholder={t("ключ")}
            value={newKey}
            onChange={(event) => setNewKey(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                addKey();
              }
            }}
          />
          <input
            type="text"
            className="ds-input ds-cf-ctl"
            aria-label={`${label} new value`}
            placeholder={t("значение")}
            value={newVal}
            onChange={(event) => setNewVal(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                addKey();
              }
            }}
          />
          <button
            type="button"
            className="ds-btn ds-btn-sm"
            disabled={!newKey.trim()}
            onClick={addKey}
          >
            +
          </button>
        </div>
      )}
    </div>
  );
}
