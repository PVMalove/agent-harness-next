/* «Diff и версии» of «Настройки» v4: on the left the coloured JSON of the draft of one file (the
   lines it changed marked), its text editor behind «Править JSON», or the JSON of a saved version;
   on the right the change set of the shared draft with a drop per change, the version
   description, «В версию» (configuration-save-draft) and «Применить…» (configuration-apply), and
   the history of `.harness/config_versions` with «+ Сохранить текущую». Every write runs through
   the confirmed configuration job; restoring a version stays in the TUI. */
import { useState } from "react";
import { Loading } from "../ds";
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { CONFIG_NAMES, parseConfiguration } from "../ws/projectScreens";
import type { ConfigName, ConfigurationFacts } from "../ws/projectScreens";
import { JsonCode, JsonValue, Pill, isStructured } from "./bits";
import { draftRequest } from "./changes";
import type { ConfigurationDraft } from "./draft";
import { shortDigest } from "./format";
import { fileState, holdsSecret, jsonLines } from "./model";

type Run = (command: string, values: Record<string, string>, reason: string) => void;

const SCHEMAS: Readonly<Record<ConfigName, string>> = { "project.json": "project.schema.json", "orchestration.json": "orchestration.schema.json" };

/** The JSON of one saved version, read with its own configuration.snapshot request. */
function VersionView({ id }: { id: string }) {
  const { t } = useI18n();
  const screen = useScreen({ type: "configuration.snapshot", params: { version: id } }, parseConfiguration);
  const version = screen.data?.version;
  if (screen.error) {
    return (
      <p className="ds-alert ds-alert-err" role="alert" data-code={screen.error.code}>
        {t("Данные не получены")}: {screen.error.message || screen.error.code}
      </p>
    );
  }
  if (!version) return <Loading label={t("Читаю версию…")} />;
  if (version.error) {
    return (
      <p className="ds-alert ds-alert-err" role="alert" id="configuration-version-error">
        {version.error}
      </p>
    );
  }
  return (
    <div className="ds-cf-version" id="configuration-version-json" data-scroll="text" tabIndex={0} role="region" aria-label={t("Содержимое версии")}>
      {CONFIG_NAMES.map((name) => {
        const file = version.files[name];
        return (
          <section key={name} data-file={name}>
            <h3 className="ds-cf-label">{`${name} · sha256 ${shortDigest(file?.digest ?? "")}`}</h3>
            {file?.exists ? <pre className="ds-cf-pre">{JSON.stringify(file.document, null, 2)}</pre> : <p className="ds-cf-note">{t("Файла нет в этой версии")}</p>}
          </section>
        );
      })}
    </div>
  );
}

export function DiffTab({ facts, draft, block, onRun }: {
  facts: ConfigurationFacts;
  draft: ConfigurationDraft;
  /** Why no write can start (no schema, a pending write), or null. */
  block: string | null;
  onRun: Run;
}) {
  const { t } = useI18n();
  const [file, setFile] = useState<ConfigName>("orchestration.json");
  const [editing, setEditing] = useState(false);
  const [version, setVersion] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const changes = draft.changes;
  const versions = facts.versions ?? [];
  const reason = block ?? draft.problem ?? (changes.length === 0 ? "Изменений нет" : null);
  const digests = Object.fromEntries(CONFIG_NAMES.map((name) => [name, facts.files[name].digest]));
  const request = () => draftRequest(changes, digests, description.trim());
  const summary = changes.map((change) => `${"remove" in change ? "−" : "±"} ${change.file}: ${change.path.join(".")}`).join("\n");
  const document = draft.document(file);
  const error = draft.error(file);
  const [word, tone] = fileState(facts, file);
  const served = facts.files[file];
  return (
    <div className="ds-cf-split ds-cf-split-diff" id="configuration-diff">
      <section className="ds-panel ds-cf-island" id="configuration-json" aria-labelledby="configuration-json-title">
        <div className="ds-cf-head">
          <div className="ds-cf-head-main">
            <h2 className="ds-cf-title ds-cf-mono-title" id="configuration-json-title">{version ? t("Версия {id}", { id: version }) : file}</h2>
            {!version && <Pill tone={tone} dot={false}>{t(word)}</Pill>}
          </div>
          <div className="ds-cf-head-main">
            {version ? (
              <button type="button" className="ds-btn ds-btn-sm" onClick={() => setVersion(null)}>
                {t("← Текущий черновик")}
              </button>
            ) : (
              <>
                <button type="button" className="ds-btn ds-btn-sm" aria-pressed={editing} disabled={block !== null || served.error !== ""} onClick={() => setEditing(!editing)}>
                  {editing ? t("Готово") : t("Править JSON")}
                </button>
                <div className="ds-cf-seg" role="group" aria-label={t("Файл")}>
                  {CONFIG_NAMES.map((name) => (
                    <button key={name} type="button" aria-pressed={file === name} onClick={() => setFile(name)}>
                      {name}
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
        {version ? (
          <VersionView key={version} id={version} />
        ) : editing ? (
          <textarea className="ds-input ds-cf-editor" aria-label={file} spellCheck={false} value={draft.text(file)} onChange={(event) => draft.setText(file, event.target.value)} />
        ) : document === null ? (
          <pre className="ds-cf-pre" data-scroll="text" tabIndex={0}>{draft.text(file)}</pre>
        ) : (
          <JsonCode lines={jsonLines(document, served.document)} label={file} id="configuration-json-code" />
        )}
        {!version && error && (
          <p className="ds-alert ds-alert-err" role="alert">
            {t(error)}
          </p>
        )}
        {!version && (
          <div className="ds-cf-actions-row ds-cf-sans">
            <span className="ds-cf-meta">{`${SCHEMAS[file]} · sha256 ${shortDigest(served.digest)}`}</span>
            {holdsSecret(served.document) && <span className="ds-cf-meta">{t("секрет замаскирован (••••••)")}</span>}
          </div>
        )}
      </section>

      <section className="ds-panel ds-cf-island" id="configuration-changes" aria-labelledby="configuration-changes-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="configuration-changes-title">{t("Черновик")}</h2>
          <Pill tone={changes.length ? "warn" : "idle"} dot={false}>{t("{count} правок", { count: changes.length })}</Pill>
        </div>
        {changes.length === 0 ? (
          <p className="ds-cf-box">{t("Черновик чист — измените параметры на вкладке «Параметры» или JSON слева, чтобы сформировать diff.")}</p>
        ) : (
          <ul className="ds-cf-changes" data-scroll="list">
            {changes.map((change) => (
              <li className="ds-cf-change" key={`${change.file}:${change.path.join(".")}`}>
                <span>
                  <code>{`${change.file} → ${change.path.join(".")}`}</code> {"remove" in change ? t("удалить") : isStructured(change.value) ? null : <code>{JSON.stringify(change.value)}</code>}
                  {!("remove" in change) && isStructured(change.value) ? <JsonValue value={change.value} label={change.path.join(".")} /> : null}
                </span>
                <button type="button" className="ds-btn ds-btn-sm" aria-label={t("Убрать правку {path}", { path: change.path.join(".") })} onClick={() => draft.revert(change.file, change.path)}>
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="ds-cf-form">
          <input className="ds-input ds-cf-ctl" aria-label={t("Описание версии")} placeholder={t("Описание версии…")} value={description} onChange={(event) => setDescription(event.target.value)} />
          <button className="ds-btn ds-btn-sm" type="button" data-run="configuration-save-draft" disabled={reason !== null} onClick={() => onRun("configuration-save-draft", { request: request() }, summary)}>
            {t("В версию")}
          </button>
          <button className="ds-btn ds-btn-sm ds-btn-primary" type="button" data-run="configuration-apply" disabled={reason !== null} onClick={() => onRun("configuration-apply", { request: request() }, summary)}>
            {t("Применить…")}
          </button>
        </div>
        {reason && reason !== "Изменений нет" && <p className="ds-alert ds-alert-err" role="alert">{t(reason)}</p>}

        <div className="ds-cf-history" id="configuration-versions">
          <div className="ds-cf-head">
            <h2 className="ds-cf-title">{t("История версий")}</h2>
            <span className="ds-cf-head-main">
              <span className="ds-cf-meta" title={facts.store_root}>{facts.store_root}</span>
              <button
                className="ds-btn ds-btn-sm"
                type="button"
                data-run="configuration-save-current"
                disabled={facts.transaction_pending}
                onClick={() => onRun("configuration-save-current", { request: JSON.stringify({ description: description.trim() }) }, "")}
              >
                + {t("Сохранить текущую")}
              </button>
            </span>
          </div>
          {versions.length === 0 ? (
            <p className="ds-cf-box">{t("В .harness/config_versions пока нет снимков. Восстановление версии доступно в TUI.")}</p>
          ) : (
            <div className="ds-cf-versions" data-scroll="list">
              {versions.map((item) => (
                <button type="button" className="ds-cf-version-row" key={item.id} data-version={item.id} aria-pressed={item.id === version} onClick={() => setVersion(item.id === version ? null : item.id)}>
                  <span className="ds-cf-row-main">
                    <b className="ds-cf-row-title">{item.id}</b>
                    <small className="ds-cf-row-sub">{[item.description, item.files.join(", "), item.package_version].filter(Boolean).join(" · ")}</small>
                    {item.problem && <small className="ds-cf-row-sub" data-tone="err">{item.problem}</small>}
                  </span>
                  <span className="ds-cf-meta">{item.created_at}</span>
                </button>
              ))}
              <p className="ds-cf-note">{t("Восстановление версии доступно в TUI.")}</p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
