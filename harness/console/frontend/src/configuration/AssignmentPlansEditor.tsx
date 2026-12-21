/* Visual role-by-role editor for orchestration.json assignment_plans (with a raw JSON toggle). */
import { useState } from "react";
import { useI18n } from "../i18n";

const TRANSPORTS = ["external", "in-process"] as const;
const EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;

type RuntimeEntry = {
  model?: string;
  effort?: string;
  profiles?: string[];
  [key: string]: unknown;
};

type RolePlan = {
  transport?: string;
  default_runtime?: string;
  write_paths?: string[];
  runtimes?: Record<string, RuntimeEntry>;
  [key: string]: unknown;
};

type PlansMap = Record<string, RolePlan>;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export function isAssignmentPlansValue(value: unknown): value is PlansMap {
  if (!isRecord(value)) return false;
  return Object.values(value).every(
    (entry) => isRecord(entry) && (entry.runtimes === undefined || isRecord(entry.runtimes)),
  );
}

export function AssignmentPlansEditor({
  value,
  onChange,
  renderRaw,
}: {
  value: PlansMap;
  onChange: (next: PlansMap) => void;
  renderRaw: () => React.ReactNode;
}) {
  const { t } = useI18n();
  const [rawMode, setRawMode] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);

  if (rawMode) {
    return (
      <div className="ds-cf-ap-wrap">
        <div className="ds-cf-ap-toolbar">
          <span className="ds-cf-meta">{t("Ролей: {count}", { count: Object.keys(value).length })}</span>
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

  const roles = Object.keys(value);

  const updateRole = (role: string, patch: Partial<RolePlan>) => {
    const current = value[role] ?? {};
    onChange({
      ...value,
      [role]: { ...current, ...patch },
    });
  };

  const updateRuntime = (role: string, runtime: string, patch: Partial<RuntimeEntry>) => {
    const current = value[role] ?? {};
    const runtimes = isRecord(current.runtimes) ? current.runtimes : {};
    const entry = isRecord(runtimes[runtime]) ? runtimes[runtime] : {};
    onChange({
      ...value,
      [role]: {
        ...current,
        runtimes: {
          ...runtimes,
          [runtime]: { ...entry, ...patch },
        },
      },
    });
  };

  return (
    <div className="ds-cf-ap-wrap" data-assignment-plans-editor="">
      <div className="ds-cf-ap-toolbar">
        <span className="ds-cf-meta">{t("Ролей: {count}", { count: roles.length })}</span>
        <button
          type="button"
          className="ds-btn ds-btn-sm"
          onClick={() => setRawMode(true)}
        >
          JSON
        </button>
      </div>
      <div className="ds-cf-ap-list">
        {roles.map((role) => {
          const plan = value[role] ?? {};
          const runtimes = isRecord(plan.runtimes) ? plan.runtimes : {};
          const runtimeNames = Object.keys(runtimes);
          const activeRuntime = typeof plan.default_runtime === "string" ? plan.default_runtime : runtimeNames[0] ?? "";
          const activeCfg = isRecord(runtimes[activeRuntime]) ? runtimes[activeRuntime] : {};
          const transport = typeof plan.transport === "string" ? plan.transport : "external";
          const isOpen = expanded === role;
          const activeModel = typeof activeCfg.model === "string" ? activeCfg.model : "";
          const activeEffort = typeof activeCfg.effort === "string" ? activeCfg.effort : "";

          return (
            <div key={role} className="ds-cf-ap-card" data-role={role} data-open={isOpen || undefined}>
              <div className="ds-cf-ap-head">
                <button
                  type="button"
                  className="ds-cf-ap-toggle"
                  aria-expanded={isOpen}
                  onClick={() => setExpanded(isOpen ? null : role)}
                >
                  <span className="ds-cf-ap-chev" aria-hidden="true">▸</span>
                  <span className="ds-cf-ap-toggle-text">
                    <b className="ds-cf-mono">{role}</b>
                    <span className="ds-cf-meta">
                      {[activeRuntime, activeModel, activeEffort].filter(Boolean).join(" · ") || "—"}
                    </span>
                  </span>
                </button>
                <div className="ds-cf-ap-controls">
                  {runtimeNames.length > 0 && (
                    <select
                      className="ds-input ds-cf-ctl"
                      aria-label={`${role} default_runtime`}
                      value={activeRuntime}
                      onChange={(event) => updateRole(role, { default_runtime: event.target.value })}
                    >
                      {runtimeNames.map((name) => (
                        <option key={name} value={name}>{name}</option>
                      ))}
                    </select>
                  )}
                  <select
                    className="ds-input ds-cf-ctl"
                    aria-label={`${role} transport`}
                    value={transport}
                    onChange={(event) => updateRole(role, { transport: event.target.value })}
                  >
                    {TRANSPORTS.map((item) => (
                      <option key={item} value={item}>{item}</option>
                    ))}
                  </select>
                </div>
              </div>
              {isOpen && runtimeNames.length > 0 && (
                <div className="ds-cf-ap-runtimes">
                  {runtimeNames.map((rt) => {
                    const entry = isRecord(runtimes[rt]) ? runtimes[rt] : {};
                    const model = typeof entry.model === "string" ? entry.model : "";
                    const effort = typeof entry.effort === "string" ? entry.effort : "";
                    const effortOptions = effort && !EFFORTS.includes(effort as (typeof EFFORTS)[number])
                      ? [effort, ...EFFORTS]
                      : [...EFFORTS];
                    return (
                      <div key={rt} className="ds-cf-ap-rt-row" data-active={rt === activeRuntime || undefined}>
                        <span className="ds-cf-mono ds-cf-ap-rt-name">{rt}</span>
                        <input
                          type="text"
                          className="ds-input ds-cf-ctl ds-cf-ap-model"
                          aria-label={`${role} ${rt} model`}
                          value={model}
                          placeholder="model"
                          onChange={(event) => updateRuntime(role, rt, { model: event.target.value })}
                        />
                        <select
                          className="ds-input ds-cf-ctl ds-cf-ap-effort"
                          aria-label={`${role} ${rt} effort`}
                          value={effort}
                          onChange={(event) => updateRuntime(role, rt, { effort: event.target.value })}
                        >
                          {!effort && <option value="">—</option>}
                          {effortOptions.map((opt) => (
                            <option key={opt} value={opt}>{opt}</option>
                          ))}
                        </select>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
