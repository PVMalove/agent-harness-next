/* «Обзор» of «Настройки» v4: the files and the store with the transactional write scheme on the
   left; the key policies of the draft (a click opens the parameter) and the section's catalog
   commands with their reversibility on the right. */
import type { ReactNode } from "react";
import { Loading } from "../ds";
import { useI18n } from "../i18n";
import type { CommandDescriptor } from "../ws/jobs";
import { CONFIG_NAMES } from "../ws/projectScreens";
import type { ConfigurationFacts } from "../ws/projectScreens";
import type { SkillProfilesSnapshot } from "../ws/skillProfiles";
import type { StoreFacts } from "../ws/types";
import { storeSchemaSummary } from "../ws/types";
import { NoData, Pill } from "./bits";
import type { ConfigurationDraft } from "./draft";
import { shortDigest } from "./format";
import { draftValue, fileState, keyOf, keyPolicies, servedValue, shown } from "./model";
import type { Tone } from "./model";
import { jsonEqual } from "./changes";

const SCHEMAS = { "project.json": "project.schema.json", "orchestration.json": "orchestration.schema.json" } as const;
const LOCK_WORDS: Readonly<Record<string, string>> = {
  synced: "lock актуален",
  stale: "lock устарел",
  absent: "lock нет",
  leftover: "lock остался без файла",
  unchecked: "lock не проверен",
};

function FileRow({ name, sub, state, tone }: { name: string; sub: string; state: ReactNode; tone: Tone }) {
  return (
    <div className="ds-cf-row" data-file={name}>
      <span className="ds-cf-row-main">
        <b className="ds-cf-row-title">{name}</b>
        <small className="ds-cf-row-sub" title={sub}>{sub}</small>
      </span>
      {typeof state === "string" ? <Pill tone={tone} dot={false}>{state}</Pill> : state}
    </div>
  );
}

function SkillProfilesRow({ profiles }: { profiles: SkillProfilesSnapshot | null }) {
  const { t, plural } = useI18n();
  if (!profiles) return <FileRow name="skill-profiles.json" sub=".harness/skill-profiles.json" state={<NoData why={t("Снимок профилей скиллов ещё не получен")} />} tone="idle" />;
  const { config, errors, lock } = profiles;
  const count = Object.keys((config.document?.profiles as Record<string, unknown> | undefined) ?? {}).length;
  const interactive = config.document?.interactive;
  const sub = config.exists
    ? [config.path, plural(count, ["профиль", "профиля", "профилей"], ["profile", "profiles"]), typeof interactive === "string" ? `interactive: ${interactive}` : null, t(LOCK_WORDS[lock.state] ?? lock.state)]
    : [config.path, t("нет — все роли видят весь набор скиллов")];
  const [word, tone]: readonly [string, Tone] = !config.exists ? ["нет файла", "idle"] : errors.length || config.problems.length ? ["ошибка", "err"] : ["valid", "ok"];
  return <FileRow name="skill-profiles.json" sub={sub.filter(Boolean).join(" · ")} state={t(word)} tone={tone} />;
}

function HookPolicyRow({ facts }: { facts: ConfigurationFacts }) {
  const { t } = useI18n();
  const policy = facts.hook_policy;
  if (!policy) return <FileRow name="hook-policy.json" sub=".harness/hook-policy.json" state={<NoData why={t("Сервер не прислал политику hooks")} />} tone="idle" />;
  if (!policy.exists) return <FileRow name="hook-policy.json" sub={`${policy.path} · ${t("не записана: её пишет harness update")}`} state={t("нет файла")} tone="warn" />;
  if (policy.error) return <FileRow name="hook-policy.json" sub={`${policy.path} · ${policy.error}`} state={t("ошибка")} tone="err" />;
  const sub = [
    policy.path,
    policy.profile ? t("профиль {profile}", { profile: policy.profile }) : null,
    t("{count} критичных guard", { count: policy.critical_guards }),
    t("{count} hooks", { count: policy.hooks }),
    policy.sha256 ? `sha256 ${shortDigest(policy.sha256)}` : null,
  ];
  return <FileRow name="hook-policy.json" sub={sub.filter(Boolean).join(" · ")} state={policy.schema !== null ? `schema ${policy.schema}` : t("valid")} tone="ok" />;
}

function StandardsRow({ facts }: { facts: ConfigurationFacts }) {
  const { t } = useI18n();
  const standards = facts.standards;
  if (!standards) {
    return <FileRow name="standards.json" sub=".harness/standards.json" state={<NoData why={t("Сервер не прислал настройки стандартов")} />} tone="idle" />;
  }
  const profile = typeof standards.document.scale_profile === "string" ? standards.document.scale_profile : "core";
  const sub = [
    standards.path,
    profile,
    standards.index_exists ? t("индекс собран") : t("индекс отсутствует"),
    standards.sha256 ? `sha256 ${shortDigest(standards.sha256)}` : t("показан документ по умолчанию"),
    ...standards.problems,
  ];
  const [word, tone]: readonly [string, Tone] =
    standards.problems.length > 0 ? ["ошибка", "err"] : standards.exists ? ["valid", "ok"] : ["по умолчанию", "idle"];
  return <FileRow name="standards.json" sub={sub.filter(Boolean).join(" · ")} state={t(word)} tone={tone} />;
}

function StoreRow({ store, pending }: { store: StoreFacts | null; pending: boolean }) {
  const { t } = useI18n();
  const why = store ? store.reason || t("Снимок Главной ещё не получен") : t("Снимок Главной ещё не получен");
  const sub = [store?.authority, store?.generation, pending ? t("есть незавершённая запись") : t("чистая транзакция")].filter(Boolean).join(" · ");
  return <FileRow name="runtime-store" sub={sub} state={storeSchemaSummary(store) ?? <NoData why={why} />} tone="ok" />;
}

/** The scheme of a configuration write: draft, digest check with a backup, confirmation, commit. */
function WriteScheme() {
  const { t } = useI18n();
  const boxes: readonly [number, number, string, string, string, Tone][] = [
    [8, 124, t("Черновик"), t("Дерево + JSON"), t("без записи"), "ok"],
    [156, 122, "sha256 + Backup", "config_versions", t("схемы JSON"), "ok"],
    [302, 122, t("Подтверждение"), t("⚠ перезапись"), "confirmAll", "warn"],
    [448, 124, t("Запись"), t("атомарный commit"), t("новый digest"), "ok"],
  ];
  return (
    <div className="ds-cf-stage">
      <svg className="ds-cf-scheme" viewBox="0 0 580 128" role="img" aria-label={t("Схема транзакционной записи")}>
        <defs>
          <marker id="cf-arrow" viewBox="0 0 8 7" refX="6.5" refY="3.5" markerWidth="5.5" markerHeight="5.5" orient="auto">
            <path d="M0 0.7 7 3.5 0 6.3z" className="ds-cf-d-head" />
          </marker>
          <marker id="cf-arrow-opt" viewBox="0 0 8 7" refX="6.5" refY="3.5" markerWidth="5.5" markerHeight="5.5" orient="auto">
            <path d="M0 0.7 7 3.5 0 6.3z" className="ds-cf-d-head-opt" />
          </marker>
        </defs>
        {[132, 278, 424].map((x) => (
          <path key={x} className="ds-cf-d-edge" d={`M ${x} 52 L ${x + 22} 52`} markerEnd="url(#cf-arrow)" />
        ))}
        <path className="ds-cf-d-opt" d="M 508 88 L 508 110 Q 508 116 502 116 L 222 116 Q 216 116 216 110 L 216 90" markerEnd="url(#cf-arrow-opt)" />
        <g className="ds-cf-d-tag">
          <rect x="276" y="106" width="172" height="16" rx="8" />
          <text x="362" y="117" textAnchor="middle">pending → configuration-recover</text>
        </g>
        {boxes.map(([x, width, title, sub, meta, tone]) => (
          <g key={x}>
            <rect className="ds-cf-d-box" data-tone={tone} x={x} y="16" width={width} height="72" rx="10" />
            <circle className="ds-cf-d-dot" data-tone={tone} cx={x + 12} cy="32" r="3.2" />
            <text className="ds-cf-d-title" x={x + 21} y="36">{title}</text>
            <text className="ds-cf-d-sub" x={x + 12} y="54">{sub}</text>
            <text className="ds-cf-d-meta" x={x + 12} y="72">{meta}</text>
          </g>
        ))}
      </svg>
    </div>
  );
}

export function OverviewTab({ facts, draft, store, profiles, commands, onParam }: {
  facts: ConfigurationFacts;
  draft: ConfigurationDraft;
  store: StoreFacts | null;
  profiles: SkillProfilesSnapshot | null;
  commands: CommandDescriptor[] | null;
  /** Opens the Parameters tab at a parameter (null: the first one). */
  onParam: (key: string | null) => void;
}) {
  const { t } = useI18n();
  const params = facts.wizard ?? [];
  return (
    <div className="ds-cf-split ds-cf-split-even" id="configuration-overview">
      <section className="ds-panel ds-cf-island" id="configuration-files" aria-labelledby="configuration-files-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="configuration-files-title">{t("Файлы и хранилище")}</h2>
          {facts.schema_installed ? <Pill tone="ok">{t("схемы активны")}</Pill> : <Pill tone="err">{t("схема не установлена")}</Pill>}
        </div>
        <div className="ds-cf-rows">
          {CONFIG_NAMES.map((name) => {
            const file = facts.files[name];
            const [word, tone] = fileState(facts, name);
            const sub = [`.harness/${name}`, SCHEMAS[name], `sha256 ${shortDigest(file.digest)}`, !file.exists ? t("показан документ по умолчанию") : null, file.error || null];
            return <FileRow key={name} name={name} sub={sub.filter(Boolean).join(" · ")} state={t(word)} tone={tone} />;
          })}
          <SkillProfilesRow profiles={profiles} />
          <HookPolicyRow facts={facts} />
          <StandardsRow facts={facts} />
          <StoreRow store={store} pending={facts.transaction_pending} />
        </div>
        <div className="ds-cf-foot">
          <div className="ds-cf-foot-head">
            <span className="ds-cf-label">{t("Транзакционная запись")}</span>
            <span className="ds-cf-meta">{t("откат версий в TUI")}</span>
          </div>
          <WriteScheme />
        </div>
      </section>

      <section className="ds-panel ds-cf-island" id="configuration-policy" aria-labelledby="configuration-policy-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="configuration-policy-title">{t("Ключевые политики")}</h2>
          <button type="button" className="ds-btn ds-btn-sm" disabled={params.length === 0} onClick={() => onParam(null)}>
            {t("Все {count} параметров →", { count: params.length })}
          </button>
        </div>
        {params.length === 0 ? (
          <p className="ds-cf-empty"><NoData why={t("Сервер не прислал каталог параметров")} /></p>
        ) : (
          <div className="ds-cf-grid">
            {keyPolicies(params).map((param) => {
              const value = draftValue(facts, draft, param);
              const dirty = !jsonEqual(value, servedValue(facts, param));
              return (
                <button type="button" className="ds-cf-chip-row" key={keyOf(param)} data-param={keyOf(param)} onClick={() => onParam(keyOf(param))}>
                  <span>{t(param.label)}</span>
                  <b data-tone={dirty ? "warn" : undefined}>{shown(value === undefined ? param.default : value)}</b>
                </button>
              );
            })}
          </div>
        )}
        <div className="ds-cf-foot ds-cf-foot-shrink" id="configuration-commands">
          <div className="ds-cf-foot-head">
            <span className="ds-cf-label">{t("Команды раздела ({count})", { count: commands?.length ?? 0 })}</span>
            <span className="ds-cf-meta">confirmAll</span>
          </div>
          {commands === null ? (
            <Loading label={t("Загрузка каталога команд…")} />
          ) : (
            <div className="ds-cf-grid ds-cf-grid-scroll" data-scroll="list">
              {commands.map((command) => (
                <div className="ds-cf-row ds-cf-row-tight" key={command.command_id} data-command={command.command_id}>
                  <span className="ds-cf-row-main">
                    <b className="ds-cf-row-title ds-cf-sans" title={t(command.title)}>{t(command.title)}</b>
                    <small className="ds-cf-row-sub">{command.command_id}</small>
                  </span>
                  <Pill tone={command.reversibility === "reversible" ? "ok" : "warn"} dot={false}>{t(command.reversibility_label)}</Pill>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
