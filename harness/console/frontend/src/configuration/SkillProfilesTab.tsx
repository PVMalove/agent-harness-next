/* «Профили скиллов» of «Настройки» v4 (ADR 0044), three columns over skill_profiles.snapshot:
   the profile of the developer session, the default worker and every external worker role with
   its skill count and start-context estimate; the selected profile with the chips of every
   installed skill, the open resolver dependencies and the start context of Claude Code and Codex
   against the budget threshold; the live JSON of the draft with the lock state, the commands to
   copy and the confirmed `configuration-skill-profiles` write. A missing hard dependency blocks
   «Применить…». */
import { useState } from "react";
import type { FormEvent } from "react";
import { Loading } from "../ds";
import { useI18n } from "../i18n";
import { estimateProfile } from "../ws/skillProfiles";
import type { JsonObject, SkillProfilesSnapshot } from "../ws/skillProfiles";
import { CopyButton, JsonCode, NoData, Pill } from "./bits";
import { jsonEqual } from "./changes";
import { jsonLines } from "./model";
import type { Tone } from "./model";
import {
  INTERACTIVE,
  NAME,
  WORKER_DEFAULT,
  addSkill,
  assign,
  createProfile,
  effectiveProfile,
  hardGaps,
  ignoreMention,
  limitOf,
  openDependencies,
  ownProfile,
  profilesOf,
  skillsOf,
  toggleSkill,
} from "./skillProfiles";

type Run = (command: string, values: Record<string, string>, reason: string) => void;

const RUNTIMES: Readonly<Record<string, string>> = { claude: "Claude Code", codex: "Codex" };
/** The non-skill sources of the start context, folded into the three parts of the bar. */
const PARTS: readonly (readonly [string, readonly string[]])[] = [
  ["инструкции", ["instructions", "import"]],
  ["rules", ["rule"]],
  ["агенты", ["agent"]],
];
const LOCK: Readonly<Record<string, readonly [string, Tone]>> = {
  synced: ["lock синхр.", "ok"],
  stale: ["lock устарел", "warn"],
  absent: ["lock нет", "idle"],
  leftover: ["lock без файла", "warn"],
  unchecked: ["lock не проверен", "err"],
};
const COMMANDS = ["harness context-budget --json", "harness update .", "harness health --fix"];
const ks = (tokens: number) => `≈${(tokens / 1000).toFixed(1)}k`;

function BudgetRow({ facts, runtime, skills, limit }: { facts: SkillProfilesSnapshot; runtime: string; skills: readonly string[]; limit: number | null }) {
  const { t, language } = useI18n();
  const base = facts.context.base[runtime] ?? {};
  const parts = PARTS.map(([label, kinds]) => [label, kinds.reduce((sum, kind) => sum + (base[kind] ?? 0), 0)] as const);
  const total = estimateProfile(facts, runtime, skills);
  const metadata = total - parts.reduce((sum, [, tokens]) => sum + tokens, 0);
  const scale = Math.max(total, limit ?? 0) * 1.08 || 1;
  const over = limit !== null && total > limit;
  const number = (value: number) => value.toLocaleString(language === "ru" ? "ru-RU" : "en-US");
  return (
    <div className="ds-cf-brow" data-runtime={runtime}>
      <span>{RUNTIMES[runtime] ?? runtime}</span>
      <span className="ds-cf-bbar" role="img" aria-label={t("{runtime}: {total} из {limit} токенов", { runtime: RUNTIMES[runtime] ?? runtime, total: number(total), limit: limit === null ? "—" : number(limit) })}>
        {parts.map(([label, tokens], index) => (tokens > 0 ? <i key={label} data-part={index} style={{ width: `${(tokens / scale) * 100}%` }} title={`${t(label)}: ${tokens}`} /> : null))}
        <i data-part="skills" data-tone={over ? "warn" : "ok"} style={{ width: `${(Math.max(metadata, 0) / scale) * 100}%` }} title={`${t("метаданные скиллов")}: ${metadata}`} />
        {limit !== null && <span className="ds-cf-blim" style={{ left: `${(limit / scale) * 100}%` }} />}
      </span>
      <span className="ds-cf-bnum" data-tone={over ? "warn" : undefined}>{`${number(total)} / ${limit === null ? "—" : number(limit)}`}</span>
    </div>
  );
}

export function SkillProfilesTab({ facts, error, onRun }: { facts: SkillProfilesSnapshot | null; error: string | null; onRun: Run }) {
  const { t, plural } = useI18n();
  const [draft, setDraft] = useState<JsonObject | null>(null);
  const [scope, setScope] = useState<string>(INTERACTIVE);
  const [picked, setPicked] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [refusal, setRefusal] = useState<string | null>(null);
  if (!facts) {
    return (
      <section className="ds-panel ds-cf-island" id="configuration-skills">
        {error ? <p className="ds-cf-empty"><span className="ds-alert ds-alert-err" role="alert">{error}</span></p> : <Loading label={t("Читаю профили скиллов…")} />}
      </section>
    );
  }
  const base = facts.config.document;
  const document = draft ?? base;
  const dirty = draft !== null && !jsonEqual(draft, base);
  const installed = facts.skills;
  const profiles = profilesOf(document);
  const names = Object.keys(profiles);
  const runtimes = Object.keys(facts.context.base).length ? Object.keys(facts.context.base) : ["claude", "codex"];
  const first = runtimes[0]!;
  const profile = picked !== null && profiles[picked] ? picked : (effectiveProfile(document, scope) ?? names[0] ?? null);
  const current = profile === null ? null : profiles[profile] ?? null;
  const open = current ? openDependencies(current, installed) : [];
  const blocked = hardGaps(document, installed);
  const limit = limitOf(document, profile);
  const window = typeof document?.context_window_tokens === "number" ? document.context_window_tokens : facts.context.context_window_tokens;
  const full = facts.context.cells.find((cell) => cell.runtime === first && cell.scope === "full");
  const scopes = [INTERACTIVE, WORKER_DEFAULT, ...facts.roles];
  const users = scopes.filter((item) => profile !== null && effectiveProfile(document, item) === profile);
  const edit = (next: JsonObject | null) => {
    if (next === null) {
      setRefusal(t("Профиль не может стать пустым"));
      return;
    }
    setRefusal(null);
    setDraft(next);
  };
  const create = (event: FormEvent) => {
    event.preventDefault();
    const typed = name.trim();
    if (!NAME.test(typed) || profiles[typed]) {
      setRefusal(t("Имя профиля: строчные буквы, цифры, «-» и «_», без повторов"));
      return;
    }
    edit(createProfile(document, typed, installed));
    setPicked(typed);
    setName("");
  };
  const apply = () =>
    onRun(
      "configuration-skill-profiles",
      { request: JSON.stringify({ document, expected: facts.config.sha256 }) },
      t("Записать .harness/skill-profiles.json и пересобрать каталоги профилей и lock; ссылки discovery переключит harness update ."),
    );
  const [lockWord, lockTone] = dirty ? (["lock устареет", "warn"] as const) : (LOCK[facts.lock.state] ?? [facts.lock.state, "idle" as Tone]);
  const fileWord = !facts.config.exists && !dirty ? "нет файла" : facts.config.problems.length || (!dirty && facts.errors.length) ? "ошибка" : "valid";

  const roleRow = (item: string) => {
    const own = ownProfile(document, item);
    const effective = effectiveProfile(document, item);
    const skills = skillsOf(document, effective, installed);
    const tokens = estimateProfile(facts, first, skills);
    const threshold = limitOf(document, effective);
    const over = threshold !== null && tokens > threshold.tokens;
    const label = item === WORKER_DEFAULT ? "worker.default" : item;
    const sub = `${effective === null ? t("все {count}", { count: skills.length }) : t("{count} скилл.", { count: skills.length })} · ${ks(tokens)}`;
    return (
      <div className="ds-cf-role" key={item} data-scope={item} data-active={scope === item || undefined} onClick={() => { setScope(item); setPicked(null); }}>
        <span className="ds-cf-role-main">
          <b>{label}</b>
          <small><i className={`ds-dot ds-dot-${over ? "warn" : "ok"}`} aria-hidden="true" />{sub}</small>
        </span>
        <select
          className="ds-input ds-cf-ctl"
          aria-label={t("Профиль {scope}", { scope: label })}
          value={own ?? ""}
          disabled={names.length === 0}
          onClick={(event) => event.stopPropagation()}
          onChange={(event) => {
            edit(assign(document ?? {}, item, event.target.value || null));
            setScope(item);
            setPicked(null);
          }}
        >
          <option value="">{item === INTERACTIVE || item === WORKER_DEFAULT ? t("весь набор") : "↳ default"}</option>
          {names.map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
      </div>
    );
  };

  return (
    <div className="ds-cf-split ds-cf-split-skills" id="configuration-skills">
      <section className="ds-panel ds-cf-island" id="configuration-skill-roles" aria-labelledby="configuration-skill-roles-title">
        <div className="ds-cf-head">
          <h2 className="ds-cf-title" id="configuration-skill-roles-title">{t("Роли → профиль")}</h2>
          <span className="ds-cf-meta">worker.roles</span>
        </div>
        <div className="ds-cf-roles" data-scroll="list">
          <span className="ds-cf-sep">{t("Сессия разработчика")}</span>
          {roleRow(INTERACTIVE)}
          <span className="ds-cf-sep">{t("Внешние worker-ы")}</span>
          {roleRow(WORKER_DEFAULT)}
          {facts.orchestration_installed ? facts.roles.map(roleRow) : <p className="ds-cf-note">{t("backend-orchestration не установлен: профили ролей не применяются.")}</p>}
        </div>
        <p className="ds-cf-note ds-cf-note-foot">
          {t("Профиль роли действует для transport: external. In-process роли и субагенты видят набор interactive; rebase и контейнерный исполнитель работают с полным набором.")}
        </p>
      </section>

      <section className="ds-panel ds-cf-island" id="configuration-skill-profile" aria-labelledby="configuration-skill-profile-title">
        <div className="ds-cf-head">
          <div className="ds-cf-head-main">
            <h2 className="ds-cf-title" id="configuration-skill-profile-title">{t("Профиль")}</h2>
            {names.length > 0 && (
              <div className="ds-cf-seg" role="group" aria-label={t("Профиль")}>
                {names.map((option) => (
                  <button key={option} type="button" aria-pressed={option === profile} onClick={() => setPicked(option)}>
                    {option}
                  </button>
                ))}
              </div>
            )}
          </div>
          <form className="ds-cf-new" onSubmit={create}>
            <input className="ds-input ds-cf-ctl" aria-label={t("Имя нового профиля")} placeholder={t("новый профиль")} value={name} onChange={(event) => setName(event.target.value)} />
            <button type="submit" className="ds-btn ds-btn-sm" disabled={name.trim() === ""}>
              + {t("профиль")}
            </button>
          </form>
        </div>
        <span className="ds-cf-meta">{profile === null ? t("профилей нет: все роли видят весь набор") : users.length ? t("использует: {scopes}", { scopes: users.map((item) => (item === WORKER_DEFAULT ? "default" : item)).join(", ") }) : t("не назначен")}</span>
        {refusal && <p className="ds-alert ds-alert-warn" role="alert">{refusal}</p>}
        {current && profile !== null ? (
          <>
            <div className="ds-cf-foot-head">
              <span className="ds-cf-label">{t("Скиллы · {count} из {total} установленных", { count: current.skills.length, total: installed.length })}</span>
              <span className="ds-cf-meta ds-cf-sans">{t("клик — включить / выключить")}</span>
            </div>
            <div className="ds-cf-skills" data-scroll="list" role="group" aria-label={t("Скиллы профиля {profile}", { profile })}>
              {installed.map((skill) => (
                <button key={skill.name} type="button" className="ds-cf-skill" aria-pressed={current.skills.includes(skill.name)} data-skill={skill.name} onClick={() => edit(toggleSkill(document!, profile, skill.name))}>
                  {skill.name}
                  <small>{skill.tokens[first] ?? 0}</small>
                </button>
              ))}
            </div>
            <div className="ds-cf-deps" id="configuration-skill-deps">
              <span className="ds-cf-label">{t("Зависимости (resolver)")}</span>
              {open.length === 0 ? (
                <div className="ds-cf-dep" data-tone="ok">
                  {t("Жёсткие ссылки закрыты, мягкие упоминания учтены")}
                  {current.ignore_mentions?.length ? ` · ignore_mentions: ${current.ignore_mentions.join(", ")}` : ""}
                </div>
              ) : (
                open.map((item) => (
                  <div className="ds-cf-dep" data-tone={item.tone} key={`${item.tone}:${item.from}:${item.dep}`} data-dep={item.dep}>
                    <span>
                      <code>{item.from}</code> →{" "}
                      {item.tone === "err" ? t("жёсткая ссылка ../{dep}/ — harness update завершится с кодом 2", { dep: item.dep }) : t("упоминание /{dep} — предупреждение files.skill_profiles", { dep: item.dep })}
                    </span>
                    <span className="ds-cf-actions">
                      <button type="button" className="ds-btn ds-btn-sm" onClick={() => edit(addSkill(document!, profile, item.dep))}>+ {item.dep}</button>
                      {item.tone === "warn" && <button type="button" className="ds-btn ds-btn-sm" onClick={() => edit(ignoreMention(document!, profile, item.dep))}>ignore_mentions</button>}
                    </span>
                  </div>
                ))
              )}
              {!dirty && facts.errors.map((line) => <div className="ds-cf-dep" data-tone="err" key={line}>{line}</div>)}
            </div>
          </>
        ) : (
          <>
            <p className="ds-cf-empty">
              {t("Файла .harness/skill-profiles.json нет: каждая роль видит весь набор из {count}. Создайте профиль, чтобы сузить стартовый контекст.", { count: plural(installed.length, ["скилла", "скиллов", "скиллов"], ["skill", "skills"]) })}
            </p>
            <div className="ds-cf-skills" data-scroll="list" role="list" aria-label={t("Установленные скиллы")}>
              {installed.map((skill) => (
                <span key={skill.name} role="listitem" className="ds-cf-skill" data-skill={skill.name}>
                  {skill.name}
                  <small>{skill.tokens[first] ?? 0}</small>
                </span>
              ))}
            </div>
          </>
        )}
        <div className="ds-cf-budget">
          <div className="ds-cf-foot-head">
            <span className="ds-cf-label">{profile === null ? t("Стартовый контекст: весь набор") : t("Стартовый контекст профиля {profile}", { profile })}</span>
            <span className="ds-cf-meta">{limit ? `${t("порог")}: ${limit.key}` : t("порог не задан")}</span>
          </div>
          {runtimes.map((runtime) => <BudgetRow key={runtime} facts={facts} runtime={runtime} skills={skillsOf(document, profile, installed)} limit={limit?.tokens ?? null} />)}
          <div className="ds-cf-legend">
            <span><i data-part="0" />{t("инструкции")}</span>
            <span><i data-part="1" />rules</span>
            <span><i data-part="2" />{t("агенты")}</span>
            <span><i data-part="skills" />{t("метаданные скиллов")}</span>
            <span>│ {t("порог")}</span>
            <span className="ds-cf-mono">
              {full ? t("весь набор: ≈{total} tok", { total: full.total_tokens }) : <NoData why={t("Оценка полного набора не получена")} />}
              {window ? ` · ${t("{share}% окна {window}k", { share: Math.round((estimateProfile(facts, first, skillsOf(document, profile, installed)) / window) * 1000) / 10, window: Math.round(window / 1000) })}` : ""}
            </span>
          </div>
        </div>
      </section>

      <section className="ds-panel ds-cf-island" id="configuration-skill-json" aria-labelledby="configuration-skill-json-title">
        <div className="ds-cf-head ds-cf-head-nowrap">
          <div className="ds-cf-head-main">
            <h2 className="ds-cf-title ds-cf-mono-title" id="configuration-skill-json-title">skill-profiles.json</h2>
            <Pill tone={fileWord === "valid" ? "ok" : fileWord === "ошибка" ? "err" : "idle"} dot={false}>{t(fileWord)}</Pill>
          </div>
          <Pill tone={lockTone} id="configuration-skill-lock">{t(lockWord)}</Pill>
        </div>
        {document === null ? (
          <p className="ds-cf-empty">{facts.config.problems.length ? facts.config.problems.join("; ") : t("Файла нет — создайте профиль, и здесь появится его JSON.")}</p>
        ) : (
          <JsonCode lines={jsonLines(document, base ?? {})} label="skill-profiles.json" id="configuration-skill-code" />
        )}
        <div className="ds-cf-skill-foot">
          <div className="ds-cf-cmds">{COMMANDS.map((command) => <CopyButton key={command} text={command} />)}</div>
          <p className="ds-cf-note">{t("Профиль сужает стартовый контекст и автовыбор скилла, но не ограничивает доступ: агент может прочитать любой SKILL.md по пути. Уже созданный dispatch работает со снимком профиля из brief.")}</p>
          <div className="ds-cf-actions-row">
            <span className="ds-cf-meta">{dirty ? t("Черновик: пересоберёт каталоги профилей и lock") : t("Изменения видны сразу")}</span>
            <span className="ds-cf-actions">
              {dirty && (
                <button type="button" className="ds-btn ds-btn-sm" onClick={() => { setDraft(null); setRefusal(null); }}>
                  {t("Сброс")}
                </button>
              )}
              <button
                type="button"
                className="ds-btn ds-btn-sm ds-btn-primary"
                data-run="configuration-skill-profiles"
                disabled={!dirty || blocked}
                title={blocked ? t("Отсутствует жёсткая зависимость: добавьте скилл в профиль") : undefined}
                onClick={apply}
              >
                {t("Применить…")}
              </button>
            </span>
          </div>
        </div>
      </section>
    </div>
  );
}
