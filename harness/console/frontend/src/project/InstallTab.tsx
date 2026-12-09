/* The «Установка и состав» tab of the v4 Project screen: the capability choice («Состав Harness»)
   with the files, skills and hooks each capability installs (open_project.snapshot `contents`)
   and the install plan with its command, the quick checks of the Home health and the install
   button. The plan and the blockers are the server's (open_project.snapshot); the checks are the
   Home counters. The install itself runs through the page's CommandPanel, always confirmed. */
import { Panel } from "../ds";
import { useI18n } from "../i18n";
import { href } from "../navigation";
import { healthTotal } from "../ws/types";
import type { HomeSnapshot } from "../ws/types";
import type { CapabilityContents, OpenProjectFacts } from "../ws/projectScreens";
import { CopyBox, Dot } from "./bits";
import type { DotTone } from "./bits";
import { ACTION_WORDS, CAPABILITY_TEXT, installCommand, targetSummary } from "./format";

type Copy = (text: string) => Promise<boolean>;

/** The Home health counters of the quick checks: the count key, its dot and its word. */
const HEALTH_PARTS: readonly (readonly ["ok" | "warn" | "fail" | "skipped", DotTone, string])[] = [
  ["ok", "ok", "пройдено"],
  ["warn", "warn", "внимание"],
  ["fail", "err", "ошибки"],
  ["skipped", "idle", "не проверено"],
];

function CapabilityPanel({ facts, chosen, onChoose }: { facts: OpenProjectFacts; chosen: string; onChoose: (name: string) => void }) {
  const { t, plural } = useI18n();
  const blocked = facts.blockers[chosen] ?? [];
  const contents = facts.contents;
  const countsText = (item: CapabilityContents) =>
    [
      plural(item.files, ["файл", "файла", "файлов"], ["file", "files"]),
      plural(item.skills, ["скилл", "скилла", "скиллов"], ["skill", "skills"]),
      plural(item.hooks, ["хук", "хука", "хуков"], ["hook", "hooks"]),
    ].join(" · ");
  return (
    <Panel title={t("Состав Harness")} id="open-project-capability" className="ds-op-caps" actions={<span className="ds-op-pill">{t("выбор capability")}</span>} fill scroll="list" label={t("Состав Harness")}>
      <div className="ds-op-cap-list" role="radiogroup" aria-label={t("Состав Harness")}>
        {Object.entries(facts.blockers).map(([name, paths]) => {
          const [title, description] = CAPABILITY_TEXT[name] ?? [name, ""];
          const installed = facts.target?.capabilities.includes(name) ?? false;
          const counts = contents[name];
          return (
            <label key={name} className="ds-op-cap" data-on={name === chosen}>
              <input type="radio" name="open-project-capability" aria-label={`${t(title)} (${name})`} checked={name === chosen} onChange={() => onChoose(name)} />
              <span className="ds-op-radio" aria-hidden="true" />
              <span className="ds-op-cap-body">
                <span className="ds-op-cap-top">
                  <b>
                    {t(title)} <code>{name}</code>
                  </b>
                  {installed ? (
                    <span className="ds-op-pill">
                      <Dot tone="ok" label="" />
                      {t("установлено")}
                    </span>
                  ) : paths.length > 0 ? (
                    <span className="ds-op-pill">
                      <Dot tone="err" label="" />
                      {t("блокер: {n}", { n: paths.length })}
                    </span>
                  ) : null}
                </span>
                <small>{description ? t(description) : name}</small>
                {counts && <span className="ds-op-cap-counts">{countsText(counts)}</span>}
              </span>
            </label>
          );
        })}
      </div>
      <p className="ds-op-text" id="open-project-capability-footer">
        {CAPABILITY_TEXT[chosen] ? t(CAPABILITY_TEXT[chosen]![2]) : chosen}
      </p>
      {blocked.length > 0 && (
        <div className="ds-op-warn" id="open-project-blockers">
          <b>{t("Установка заблокирована — проверьте изменённые пути:")}</b>
          <span>
            {blocked.map((item, index) => (
              <span key={item}>
                {index > 0 && ", "}
                <code>{item}</code>
              </span>
            ))}
          </span>
        </div>
      )}
    </Panel>
  );
}

function QuickChecks({ home, online, onMode }: { home: HomeSnapshot | null; online: boolean; onMode: (online: boolean) => void }) {
  const { t } = useI18n();
  const health = home?.health ?? null;
  const total = health ? healthTotal(health) : 0;
  return (
    <div className="ds-op-box ds-op-quick" id="open-project-checks">
      <div className="ds-op-quick-head">
        <b>{health && total ? `${t("Предварительные проверки")} · ${health.ok}/${total}` : t("Предварительные проверки")}</b>
        <span className="ds-filter" role="group" aria-label={t("Режим проверки")}>
          <button type="button" aria-pressed={!online} onClick={() => onMode(false)}>
            {t("Офлайн")}
          </button>
          <button type="button" aria-pressed={online} onClick={() => onMode(true)}>
            {t("Онлайн")}
          </button>
        </span>
      </div>
      {health && total ? (
        <>
          <div className="ds-op-bar" role="img" aria-label={t("{ok} из {total} пройдено", { ok: health.ok, total })}>
            {HEALTH_PARTS.map(([key, tone]) => (
              <span key={key} data-tone={tone} style={{ width: `${(health[key] / total) * 100}%` }} />
            ))}
          </div>
          <div className="ds-op-quick-foot">
            <span className="ds-op-legend" id="open-project-health">
              {HEALTH_PARTS.map(([key, tone, word], index) => (
                <span key={key} data-key={key}>
                  {index > 0 && <span aria-hidden="true"> · </span>}
                  <Dot tone={tone} label={t(word)} /> {health[key]}
                </span>
              ))}
            </span>
            <span className="ds-op-links">
              <a href={href("configuration")}>{t("Настройки →")}</a>
              <span aria-hidden="true"> · </span>
              <a href={href("diagnostics")}>{t("Диагностика →")}</a>
            </span>
          </div>
        </>
      ) : (
        <span className="ds-op-hint">{t("нет данных · снимок Главной ещё не получен")}</span>
      )}
    </div>
  );
}

function PlanPanel({ facts, home, chosen, online, onMode, copied, onCopy, onInstall }: {
  facts: OpenProjectFacts;
  home: HomeSnapshot | null;
  chosen: string;
  online: boolean;
  onMode: (online: boolean) => void;
  copied: string;
  onCopy: Copy;
  onInstall: () => void;
}) {
  const { t } = useI18n();
  const target = facts.target;
  const blocked = facts.blockers[chosen] ?? [];
  const summary = target ? targetSummary(target, t) : null;
  const reason = target === null ? t(facts.error || "План появится после проверки пути.") : blocked.length ? t("Разберите блокер перед установкой") : "";
  return (
    <Panel
      title={t("План установки")}
      id="open-project-plan"
      className="ds-op-plan"
      actions={target ? <span className="ds-op-pill">{t("действие: {action}", { action: t(ACTION_WORDS[target.action]) })}</span> : undefined}
      fill
      scroll="text"
      label={t("План установки")}
    >
      {target && summary ? (
        <>
          <div className="ds-op-box">
            <dl className="ds-op-kv" id="open-project-plan-summary">
              <dt>{t("Проект")}</dt>
              <dd>
                {target.repo}
                <small data-kind={summary.kind} title={summary.first}>
                  {summary.facts}
                </small>
              </dd>
              <dt>{t("Состав")}</dt>
              <dd>{`${CAPABILITY_TEXT[chosen] ? t(CAPABILITY_TEXT[chosen]![0]) : "Capability"} (${chosen})`}</dd>
              <dt>{t("Конфликты")}</dt>
              <dd data-tone={blocked.length ? "err" : target.conflicts.length ? "warn" : "ok"}>
                {blocked.length ? t("заблокировано: {n}", { n: blocked.length }) : target.conflicts.length ? target.conflicts.join(", ") : t("нет")}
              </dd>
            </dl>
          </div>
          {target.conflicts.length > 0 && <p className="ds-op-warn">{t("Force/replace не включены. При конфликте операция остановится.")}</p>}
          <b className="ds-op-label">{t("Команда установки")}</b>
          <CopyBox command={installCommand(target, chosen)} id="open-project-install-command" copyId="open-project-install-copy" copied={copied} onCopy={onCopy} />
        </>
      ) : (
        <p className="ds-op-warn" role="status">{reason}</p>
      )}
      <QuickChecks home={home} online={online} onMode={onMode} />
      <div className="ds-op-foot ds-op-foot-row">
        <span className="ds-op-hint">{reason || t("Перед запуском откроется подтверждение")}</span>
        <button id="open-project-install" className="ds-btn ds-btn-primary" type="button" disabled={!target || blocked.length > 0} title={reason || undefined} onClick={onInstall}>
          {t("Установить")}
        </button>
      </div>
    </Panel>
  );
}

export function InstallTab(props: {
  facts: OpenProjectFacts;
  home: HomeSnapshot | null;
  chosen: string;
  onChoose: (name: string) => void;
  online: boolean;
  onMode: (online: boolean) => void;
  copied: string;
  onCopy: Copy;
  onInstall: () => void;
}) {
  return (
    <div className="ds-op-install">
      <CapabilityPanel facts={props.facts} chosen={props.chosen} onChoose={props.onChoose} />
      <PlanPanel {...props} />
    </div>
  );
}
