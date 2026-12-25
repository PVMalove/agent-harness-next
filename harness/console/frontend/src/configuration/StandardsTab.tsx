/* «Стандарты» of «Настройки»: structured and raw JSON editor for `.harness/standards.json`,
   plus a read-only summary of `project.json -> standards_rag` with a link to Parameters. Every
   write runs through the confirmed `configuration-standards` server job. */
import { useMemo, useState } from "react";
import { useI18n } from "../i18n";
import type { ConfigurationFacts, JsonObject, StandardsFacts, StandardsSchemaInfo } from "../ws/projectScreens";
import { NoData, Pill } from "./bits";
import { shortDigest } from "./format";

type Run = (command: string, values: Record<string, string>, reason: string) => void;

function cloneDoc(doc: JsonObject): JsonObject {
  return JSON.parse(JSON.stringify(doc)) as JsonObject;
}

function validateStandardsDoc(doc: unknown, schema: StandardsSchemaInfo): string[] {
  if (doc === null || typeof doc !== "object" || Array.isArray(doc)) {
    return [".harness/standards.json must be a JSON object"];
  }
  const obj = doc as Record<string, unknown>;
  const problems: string[] = [];
  const allowedTop = new Set([
    "$schema",
    "languages",
    "technologies",
    "custom_technologies",
    "scale_profile",
    "architecture",
    "context_package",
    "rag",
  ]);
  for (const key of Object.keys(obj)) {
    if (!allowedTop.has(key)) problems.push(`Unknown field: ${key}`);
  }
  if (obj.scale_profile !== undefined && (typeof obj.scale_profile !== "string" || !schema.scale_profiles.includes(obj.scale_profile))) {
    problems.push(`scale_profile must be one of: ${schema.scale_profiles.join(", ")}`);
  }
  if (obj.architecture !== undefined && (typeof obj.architecture !== "string" || !schema.architectures.includes(obj.architecture))) {
    problems.push(`architecture must be one of: ${schema.architectures.join(", ")}`);
  }
  if (obj.languages !== undefined) {
    if (!Array.isArray(obj.languages) || obj.languages.length < 1 || !obj.languages.every((item) => typeof item === "string" && schema.languages.includes(item))) {
      problems.push(`languages must be a non-empty subset of: ${schema.languages.join(", ")}`);
    }
  }
  if (obj.technologies !== undefined) {
    if (!Array.isArray(obj.technologies) || !obj.technologies.every((item) => typeof item === "string" && schema.technologies.includes(item))) {
      problems.push(`technologies must contain only known slugs`);
    }
  }
  if (obj.custom_technologies !== undefined) {
    const pattern = new RegExp(`^(?:${schema.custom_technology_pattern})$`);
    if (!Array.isArray(obj.custom_technologies) || !obj.custom_technologies.every((item) => typeof item === "string" && pattern.test(item))) {
      problems.push(`custom_technologies entries must match ${schema.custom_technology_pattern}`);
    }
  }
  if (obj.context_package !== undefined) {
    if (obj.context_package === null || typeof obj.context_package !== "object" || Array.isArray(obj.context_package)) {
      problems.push("context_package must be an object");
    } else {
      const maxTokens = (obj.context_package as Record<string, unknown>).max_tokens;
      if (maxTokens !== undefined && (typeof maxTokens !== "number" || !Number.isInteger(maxTokens) || maxTokens < 1)) {
        problems.push("context_package.max_tokens must be an integer >= 1");
      }
    }
  }
  if (obj.rag !== undefined) {
    if (obj.rag === null || typeof obj.rag !== "object" || Array.isArray(obj.rag)) {
      problems.push("rag must be an object");
    } else {
      const rag = obj.rag as Record<string, unknown>;
      for (const k of ["top_k", "max_tokens"]) {
        if (rag[k] !== undefined && (typeof rag[k] !== "number" || !Number.isInteger(rag[k]) || (rag[k] as number) < 1)) {
          problems.push(`rag.${k} must be an integer >= 1`);
        }
      }
      if (rag.min_similarity !== undefined) {
        if (typeof rag.min_similarity !== "number" || !Number.isFinite(rag.min_similarity) || rag.min_similarity < 0 || rag.min_similarity > 1) {
          problems.push("rag.min_similarity must be between 0.0 and 1.0");
        }
      }
      if (rag.model !== undefined && (typeof rag.model !== "string" || rag.model.length < 1)) {
        problems.push("rag.model must be a non-empty string");
      }
    }
  }
  return problems;
}

function toggleValue(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function objOf(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

export function StandardsTab({
  facts,
  configFacts,
  onRun,
  onOpenParam,
}: {
  facts: StandardsFacts | undefined;
  configFacts: ConfigurationFacts;
  onRun: Run;
  onOpenParam: (key: string) => void;
}) {
  const { t } = useI18n();
  if (!facts) {
    return (
      <section className="ds-panel ds-cf-island" id="configuration-standards">
        <p className="ds-cf-empty">
          <NoData why={t("Сервер не прислал настройки стандартов")} />
        </p>
      </section>
    );
  }
  return <StandardsEditor facts={facts} configFacts={configFacts} onRun={onRun} onOpenParam={onOpenParam} />;
}

function StandardsEditor({
  facts,
  configFacts,
  onRun,
  onOpenParam,
}: {
  facts: StandardsFacts;
  configFacts: ConfigurationFacts;
  onRun: Run;
  onOpenParam: (key: string) => void;
}) {
  const { t } = useI18n();
  const [draft, setDraft] = useState<JsonObject>(() => cloneDoc(facts.document));
  const [jsonMode, setJsonMode] = useState(false);
  const [rawText, setRawText] = useState(() => JSON.stringify(facts.document, null, 2));

  const parsedJson = useMemo(() => {
    if (!jsonMode) return { doc: draft as unknown, error: null as string | null };
    try {
      return { doc: JSON.parse(rawText) as unknown, error: null as string | null };
    } catch (err) {
      return { doc: null, error: err instanceof Error ? err.message : String(err) };
    }
  }, [jsonMode, rawText, draft]);

  const problems = useMemo(() => {
    if (parsedJson.error) return [parsedJson.error];
    return validateStandardsDoc(parsedJson.doc, facts.schema);
  }, [parsedJson, facts.schema]);

  const baseText = useMemo(() => JSON.stringify(facts.document, null, 2), [facts.document]);
  const nextText = useMemo(() => {
    if (parsedJson.error || parsedJson.doc === null) return rawText;
    return JSON.stringify(parsedJson.doc, null, 2);
  }, [parsedJson, rawText]);
  const dirty = nextText !== baseText;

  const update = (mutator: (next: JsonObject) => void) => {
    const next = cloneDoc(draft);
    mutator(next);
    setDraft(next);
    setRawText(JSON.stringify(next, null, 2));
  };

  const switchMode = (toJson: boolean) => {
    if (toJson) {
      setRawText(JSON.stringify(draft, null, 2));
      setJsonMode(true);
      return;
    }
    if (!parsedJson.error && parsedJson.doc !== null && typeof parsedJson.doc === "object" && !Array.isArray(parsedJson.doc)) {
      setDraft(cloneDoc(parsedJson.doc as JsonObject));
      setJsonMode(false);
    }
  };

  const save = () => {
    if (problems.length > 0 || !parsedJson.doc) return;
    const request = JSON.stringify({ document: parsedJson.doc, expected: facts.sha256 });
    onRun("configuration-standards", { request }, `${facts.path} · sha256 ${shortDigest(facts.sha256)}`);
  };

  const projectRag = objOf(configFacts.files["project.json"]?.document?.standards_rag);
  const cp = objOf(draft.context_package);
  const rag = objOf(draft.rag);
  const languages = stringList(draft.languages);
  const technologies = stringList(draft.technologies);
  const customTechnologies = stringList(draft.custom_technologies);

  return (
    <div className="ds-cf-split ds-cf-split-even" id="configuration-standards">
      <section className="ds-panel ds-cf-island" aria-labelledby="standards-editor-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="standards-editor-title">{facts.path}</h2>
          <div className="ds-cf-head-actions">
            <Pill tone={facts.index_exists ? "ok" : "warn"}>
              {facts.index_exists ? t("индекс собран") : t("индекс отсутствует")}
            </Pill>
            <button
              type="button"
              className="ds-btn ds-btn-sm"
              id="standards-toggle-json"
              onClick={() => switchMode(!jsonMode)}
            >
              {jsonMode ? t("Форма") : t("Править JSON")}
            </button>
          </div>
        </div>

        <div className="ds-cf-rows">
          <div className="ds-cf-row ds-cf-standards-rag" id="standards-rag-card">
            <span className="ds-cf-row-main">
              <b className="ds-cf-row-title">project.json → standards_rag</b>
              <small className="ds-cf-row-sub">
                enabled={String(projectRag.enabled ?? false)} · top_k={String(projectRag.top_k ?? 5)} · min_recall_at_5={String(projectRag.min_recall_at_5 ?? 0)} · max_noise_ratio={String(projectRag.max_noise_ratio ?? 1)}
              </small>
            </span>
            <button
              type="button"
              className="ds-btn ds-btn-sm"
              id="open-standards-rag"
              onClick={() => onOpenParam("project.json:standards_rag.enabled")}
            >
              {t("Открыть standards_rag")}
            </button>
          </div>
        </div>

        {jsonMode ? (
          <textarea
            id="standards-json-input"
            className="ds-input ds-cf-editor"
            data-scroll="text"
            aria-label={t("JSON настроек стандартов")}
            rows={18}
            value={rawText}
            onChange={(event) => setRawText(event.target.value)}
          />
        ) : (
          <div className="ds-cf-rows ds-cf-list ds-cf-standards-form" id="standards-form" data-scroll="list" tabIndex={0} role="region" aria-labelledby="standards-editor-title">
            <label className="ds-cf-row">
              <span>scale_profile</span>
              <select
                className="ds-input"
                aria-label="scale_profile"
                value={typeof draft.scale_profile === "string" ? draft.scale_profile : "core"}
                onChange={(event) => update((next) => { next.scale_profile = event.target.value; })}
              >
                {facts.schema.scale_profiles.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
            <label className="ds-cf-row">
              <span>architecture</span>
              <select
                className="ds-input"
                aria-label="architecture"
                value={typeof draft.architecture === "string" ? draft.architecture : ""}
                onChange={(event) => update((next) => {
                  if (event.target.value === "") delete next.architecture;
                  else next.architecture = event.target.value;
                })}
              >
                <option value="">—</option>
                {facts.schema.architectures.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
            <div className="ds-cf-row">
              <span>languages</span>
              <div className="ds-cf-checks">
                {facts.schema.languages.map((lang) => (
                  <label key={lang}>
                    <input
                      type="checkbox"
                      checked={languages.includes(lang)}
                      onChange={() => update((next) => { next.languages = toggleValue(languages, lang); })}
                    />{" "}
                    {lang}
                  </label>
                ))}
              </div>
            </div>
            <label className="ds-cf-row">
              <span>technologies</span>
              <input
                className="ds-input"
                aria-label="technologies"
                type="text"
                value={technologies.join(", ")}
                onChange={(event) => update((next) => {
                  next.technologies = event.target.value.split(",").map((s) => s.trim()).filter(Boolean);
                })}
              />
            </label>
            <label className="ds-cf-row">
              <span>custom_technologies</span>
              <input
                className="ds-input"
                aria-label="custom_technologies"
                type="text"
                value={customTechnologies.join(", ")}
                onChange={(event) => update((next) => {
                  next.custom_technologies = event.target.value.split(",").map((s) => s.trim()).filter(Boolean);
                })}
              />
            </label>
            <label className="ds-cf-row">
              <span>context_package.max_tokens</span>
              <input
                className="ds-input ds-cf-ctl-num"
                aria-label="context_package.max_tokens"
                type="number"
                min={1}
                value={String(cp.max_tokens ?? 4000)}
                onChange={(event) => update((next) => {
                  next.context_package = { ...cp, max_tokens: Number(event.target.value) };
                })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.enabled</span>
              <input
                aria-label="rag.enabled"
                type="checkbox"
                checked={Boolean(rag.enabled)}
                onChange={(event) => update((next) => { next.rag = { ...rag, enabled: event.target.checked }; })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.vector</span>
              <input
                aria-label="rag.vector"
                type="checkbox"
                checked={Boolean(rag.vector)}
                onChange={(event) => update((next) => { next.rag = { ...rag, vector: event.target.checked }; })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.top_k</span>
              <input
                className="ds-input ds-cf-ctl-num"
                aria-label="rag.top_k"
                type="number"
                min={1}
                value={String(rag.top_k ?? 5)}
                onChange={(event) => update((next) => { next.rag = { ...rag, top_k: Number(event.target.value) }; })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.min_similarity</span>
              <input
                className="ds-input ds-cf-ctl-num"
                aria-label="rag.min_similarity"
                type="number"
                min={0}
                max={1}
                step={0.05}
                value={String(rag.min_similarity ?? 0)}
                onChange={(event) => update((next) => { next.rag = { ...rag, min_similarity: Number(event.target.value) }; })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.max_tokens</span>
              <input
                className="ds-input ds-cf-ctl-num"
                aria-label="rag.max_tokens"
                type="number"
                min={1}
                value={String(rag.max_tokens ?? 4000)}
                onChange={(event) => update((next) => { next.rag = { ...rag, max_tokens: Number(event.target.value) }; })}
              />
            </label>
            <label className="ds-cf-row">
              <span>rag.model</span>
              <input
                className="ds-input"
                aria-label="rag.model"
                type="text"
                value={typeof rag.model === "string" ? rag.model : ""}
                onChange={(event) => update((next) => {
                  const nextRag = { ...rag };
                  if (event.target.value === "") delete nextRag.model;
                  else nextRag.model = event.target.value;
                  next.rag = nextRag;
                })}
              />
            </label>
          </div>
        )}

        <div className="ds-cf-foot">
          <button
            type="button"
            className="ds-btn ds-btn-primary"
            id="standards-save"
            disabled={!dirty || problems.length > 0}
            onClick={save}
          >
            {t("Сохранить standards.json")}
          </button>
        </div>
      </section>

      <section className="ds-panel ds-cf-island" aria-labelledby="standards-diff-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="standards-diff-title">{t("Проверка и JSON")}</h2>
          <Pill tone={problems.length > 0 ? "err" : dirty ? "warn" : "ok"}>
            {problems.length > 0 ? t("ошибка") : dirty ? t("есть правки") : t("без изменений")}
          </Pill>
        </div>
        {problems.length > 0 && (
          <ul className="ds-alert ds-alert-err" id="standards-problems" role="alert">
            {problems.map((problem, index) => <li key={index}>{problem}</li>)}
          </ul>
        )}
        <pre className="ds-cf-pre ds-cf-standards-pre" id="standards-json-preview" data-scroll="text" tabIndex={0} role="region" aria-labelledby="standards-diff-title">{nextText}</pre>
      </section>
    </div>
  );
}
