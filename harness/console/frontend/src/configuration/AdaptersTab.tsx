/* «Адаптеры» of «Настройки» v4: four figures of the runtime adapter preview (current share,
   differing files, missing adapters, the capability set and its guards), the managed adapter files
   with the CLI each starts and the diagnosis of the selected one, and the update plan with its
   fingerprint and the confirmed `configuration-adapters` run. */
import { useState } from "react";
import { useI18n } from "../i18n";
import type { AdapterCli, ConfigurationFacts } from "../ws/projectScreens";
import { Pill } from "./bits";
import { adapterStem, adapterTitle } from "./model";
import type { Tone } from "./model";

type Run = (command: string, values: Record<string, string>, reason: string) => void;

const STATUS: Readonly<Record<string, readonly [string, Tone]>> = {
  current: ["актуален", "ok"],
  outdated: ["требует обновления", "warn"],
  missing: ["не установлен", "idle"],
};
/** What each state of an adapter means, as runtime_adapters.py decides it. */
const DIAGNOSIS: Readonly<Record<string, string>> = {
  current: "Регулярный файл под управлением Harness; содержимое совпадает с эталонным снимком пакета.",
  outdated: "Файл отличается от эталонного снимка пакета; перезапись только после подтверждения, --force выключен.",
  missing: "Файла нет: обновление адаптеров создаст его из снимка пакета.",
};

function cliText(t: (text: string, values?: Record<string, string | number>) => string, cli: AdapterCli | undefined): string | null {
  if (!cli || cli.cli === null) return null;
  if (cli.cli === "") return t("CLI: встроен");
  return cli.found ? t("CLI {cli}: найден в PATH", { cli: cli.cli }) : t("CLI {cli}: не найден в PATH", { cli: cli.cli });
}

/** The ring of current adapters (green) and differing ones (amber) over the total. */
function Ring({ current, outdated, total }: { current: number; outdated: number; total: number }) {
  const { t } = useI18n();
  const length = 164;
  const ok = total ? Math.round((current / total) * length) : 0;
  const warn = total ? Math.round((outdated / total) * length) : 0;
  return (
    <svg className="ds-cf-ring" viewBox="0 0 68 68" role="img" aria-label={t("Доля актуальных адаптеров")}>
      <circle className="ds-cf-ring-track" cx="34" cy="34" r="26" />
      {ok > 0 && <circle className="ds-cf-ring-ok" cx="34" cy="34" r="26" strokeDasharray={`${ok} ${length}`} transform="rotate(-90 34 34)" />}
      {warn > 0 && <circle className="ds-cf-ring-warn" cx="34" cy="34" r="26" strokeDasharray={`${warn} ${length}`} strokeDashoffset={-(ok + 4)} transform="rotate(-90 34 34)" />}
      <text className="ds-cf-ring-text" x="34" y="38" textAnchor="middle">{total ? `${Math.round((current / total) * 100)}%` : "—"}</text>
    </svg>
  );
}

export function AdaptersTab({ facts, onRun }: { facts: ConfigurationFacts; onRun: Run }) {
  const { t } = useI18n();
  const preview = facts.adapters.preview;
  const [selected, setSelected] = useState<string | null>(null);
  if (preview === null) {
    return (
      <section className="ds-panel ds-cf-island" id="configuration-adapters">
        <h2 className="ds-cf-title">{t("Адаптеры runtime")}</h2>
        <p className="ds-alert ds-alert-err">{t(facts.adapters.error)}</p>
      </section>
    );
  }
  const items = preview.adapters;
  const of = (status: string) => items.filter((item) => item.status === status);
  const [current, outdated, missing] = [of("current"), of("outdated"), of("missing")];
  const names = (list: typeof items) => list.map((item) => adapterStem(item.path)).join(", ");
  const chosen = items.find((item) => item.path === selected) ?? outdated[0] ?? items[0] ?? null;
  const cli = (path: string) => facts.adapter_cli?.find((item) => item.path === path);
  const lines = preview.text.split("\n").filter((line) => line.trim() !== "");
  const disabled = preview.blocked || facts.transaction_pending;
  return (
    <div className="ds-cf-tab-stack" id="configuration-adapters">
      <div className="ds-cf-kpis" id="configuration-adapter-kpis">
        <div className="ds-cf-kpi">
          <Ring current={current.length} outdated={outdated.length} total={items.length} />
          <span className="ds-cf-kpi-main">
            <span className="ds-cf-kpi-label">{t("Актуальность")}</span>
            <b className="ds-cf-kpi-value">{t("{done} из {total}", { done: current.length, total: items.length })}</b>
            <small className="ds-cf-kpi-sub">{current.length ? t("{names} совпал по sha256", { names: names(current) }) : t("ни один не совпал")}</small>
          </span>
        </div>
        <div className="ds-cf-kpi">
          <span className="ds-cf-kpi-main">
            <span className="ds-cf-kpi-label">{t("Расхождения")}</span>
            <b className="ds-cf-kpi-value" data-tone={outdated.length ? "warn" : undefined}>{t("{count} файл.", { count: outdated.length })}</b>
            <small className="ds-cf-kpi-sub">{outdated.length ? outdated.map((item) => [adapterStem(item.path), item.problem].filter(Boolean).join(" · ")).join(", ") : t("конфликтов нет")}</small>
          </span>
        </div>
        <div className="ds-cf-kpi">
          <span className="ds-cf-kpi-main">
            <span className="ds-cf-kpi-label">{t("Не установлены")}</span>
            <b className="ds-cf-kpi-value">{t("{count} шабл.", { count: missing.length })}</b>
            <small className="ds-cf-kpi-sub">{missing.length ? t("{names} · будет создан", { names: names(missing) }) : t("все файлы на месте")}</small>
          </span>
        </div>
        <div className="ds-cf-kpi">
          <span className="ds-cf-kpi-main">
            <span className="ds-cf-kpi-label">{t("Профиль и защита")}</span>
            <b className="ds-cf-kpi-value" title={preview.capabilities.join(", ")}>{preview.capabilities[0] ?? "—"}</b>
            <small className="ds-cf-kpi-sub">{[preview.capabilities.length > 1 ? `+${preview.capabilities.length - 1}` : null, t("--force выкл · transport фикс.")].filter(Boolean).join(" · ")}</small>
          </span>
        </div>
      </div>

      <div className="ds-cf-split ds-cf-split-adapters">
        <section className="ds-panel ds-cf-island" id="configuration-adapter-files" aria-labelledby="configuration-adapter-files-title">
          <div className="ds-cf-head">
            <h2 className="ds-cf-title" id="configuration-adapter-files-title">{t("Управляемые файлы")}</h2>
            <span className="ds-cf-meta">.harness/adapters/</span>
          </div>
          <div className="ds-cf-rows ds-cf-list" data-scroll="list">
            {items.map((item) => {
              const [word, tone] = STATUS[item.status] ?? [item.status, "idle" as Tone];
              const sub = [item.path, cliText(t, cli(item.path)), item.problem ? `⚠ ${item.problem}` : null].filter(Boolean).join(" · ");
              return (
                <button type="button" className="ds-cf-row ds-cf-row-button" key={item.path} data-adapter={item.path} aria-pressed={item.path === chosen?.path} onClick={() => setSelected(item.path)}>
                  <span className="ds-cf-row-main">
                    <b className="ds-cf-row-title">{adapterTitle(item.path)}</b>
                    <small className="ds-cf-row-sub" title={sub}>{sub}</small>
                  </span>
                  <Pill tone={tone}>{t(word)}</Pill>
                </button>
              );
            })}
          </div>
          {chosen && (
            <div className="ds-cf-note-box" id="configuration-adapter-diagnosis">
              <div className="ds-cf-foot-head">
                <b className="ds-cf-mono">{t("Диагностика · {name}", { name: adapterStem(chosen.path) })}</b>
                <span className="ds-cf-meta">runtime_adapters.py</span>
              </div>
              <p>{[t(DIAGNOSIS[chosen.status] ?? chosen.status), chosen.problem ? `⚠ ${chosen.problem}` : null, cliText(t, cli(chosen.path))].filter(Boolean).join(" ")}</p>
            </div>
          )}
        </section>

        <section className="ds-panel ds-cf-island" id="configuration-adapter-plan" aria-labelledby="configuration-adapter-plan-title">
          <div className="ds-cf-head">
            <h2 className="ds-cf-title" id="configuration-adapter-plan-title">{t("План обновления")}</h2>
            <Pill tone="warn" dot={false}>{t("⚠ перезапись")}</Pill>
          </div>
          <pre className="ds-cf-plan" data-scroll="text" tabIndex={0} role="region" aria-label={t("План обновления")}>
            {lines.map((line, index) => (
              <span key={index} className="ds-cf-plan-line" data-tone={/^\s*(⚠|~)/.test(line) || /конфликт|локальн/i.test(line) ? "warn" : /^\s*(✔|✓)/.test(line) ? "ok" : undefined}>
                {line}
                {"\n"}
              </span>
            ))}
          </pre>
          <dl className="ds-cf-kv">
            <div><dt>Fingerprint</dt><dd title={preview.fingerprint}>{`${preview.fingerprint.slice(0, 12)}…`}</dd></div>
            <div><dt>Symlink guard</dt><dd data-tone="ok">{t("отклоняет симлинки")}</dd></div>
            <div><dt>{t("Команда")}</dt><dd>configuration-adapters</dd></div>
            <div><dt>{t("Подтверждение")}</dt><dd>{t("обязательно (confirmAll)")}</dd></div>
          </dl>
          {preview.blocked && <p className="ds-alert ds-alert-warn">{t(preview.reason)}</p>}
          <div className="ds-cf-actions-row">
            <span className="ds-cf-meta ds-cf-sans">{t("Консоль не включает --force и не меняет transport.")}</span>
            <button
              className="ds-btn ds-btn-primary"
              type="button"
              data-run="configuration-adapters"
              disabled={disabled}
              onClick={() => onRun("configuration-adapters", { request: JSON.stringify({ fingerprint: preview.fingerprint }) }, preview.text)}
            >
              ↻ {t("Обновить адаптеры")}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
