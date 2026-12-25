/* Settings (#/configuration), design v4 R12 (docs/rfc/web-console-v4.md §3): five pill tabs over
   configuration.snapshot and skill_profiles.snapshot. «Обзор»: the files and the store, the write
   scheme, the key policies and the section's commands. «Адаптеры»: the runtime adapter dashboard
   and its update plan. «Параметры»: the JSON outline, the fields with their info, the AI chat and
   the live JSON. «Профили скиллов»: roles → profile, the skills of a profile with the resolver
   dependencies and the start context, the live JSON of skill-profiles.json. «Diff и версии»: the
   JSON of a file, the change set of the one shared draft and the saved versions. The Parameters
   and JSON views only edit the draft; every write (apply, draft version, adapters, current
   version, recovery, skill profiles) runs only through the CommandPanel of the job section
   `configuration`, and every run opens the confirmation first. Restore stays in the TUI. */
import { useEffect, useRef, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { AdaptersTab } from "../configuration/AdaptersTab";
import { Pill } from "../configuration/bits";
import { draftRequest } from "../configuration/changes";
import { DiffTab } from "../configuration/DiffTab";
import { useConfigurationDraft } from "../configuration/draft";
import type { ConfigurationDraft } from "../configuration/draft";
import { NO_SCHEMA, PENDING, writeBlock } from "../configuration/format";
import { OverviewTab } from "../configuration/OverviewTab";
import { ParametersTab } from "../configuration/ParametersTab";
import { SkillProfilesTab } from "../configuration/SkillProfilesTab";
import { StandardsTab } from "../configuration/StandardsTab";
import { downloadJson } from "../diagnostics/exportReport";
import { PageHeader, PipeTabs, RefreshButton, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { Icon } from "../icons";
import { useScreen } from "../screens/useScreen";
import { useConsole } from "../useConsole";
import { TabPanel } from "../views/Tabs";
import type { CommandDescriptor } from "../ws/jobs";
import { CONFIG_NAMES, parseConfiguration } from "../ws/projectScreens";
import type { ConfigurationFacts } from "../ws/projectScreens";
import { parseSkillProfiles } from "../ws/skillProfiles";
import type { SkillProfilesSnapshot } from "../ws/skillProfiles";
import type { StoreFacts } from "../ws/types";
import type { Tone } from "../configuration/model";

type Tab = "overview" | "adapters" | "parameters" | "skills" | "standards" | "diff";
type Run = (command: string, values: Record<string, string>, reason: string) => void;

/** The catalog commands of the configuration section, as the CommandPanel asks for them; null
    until the catalog reply arrives. Held by the route, so a tab switch keeps them. */
function useSectionCommands(): CommandDescriptor[] | null {
  const { client } = useConsole();
  const [commands, setCommands] = useState<CommandDescriptor[] | null>(null);
  useEffect(
    () =>
      client.subscribeJobs((event) => {
        if (event.type === "commands" && event.section === "configuration") setCommands(event.commands);
      }),
    [client],
  );
  return commands;
}

interface ProfilesRead {
  data: SkillProfilesSnapshot | null;
  error: string | null;
  loading: boolean;
}

/** Reads skill_profiles.snapshot and hands it to the route. The route mounts it only after
    configuration.snapshot has answered: the server keeps at most eight unfinished requests per
    connection, and while the configuration snapshot pages in, the shell, the section catalog and
    the job list hold the others (a fifth request is refused as `busy`). */
function SkillProfilesSource({ onRead, refresher }: { onRead: (read: ProfilesRead) => void; refresher: { current: (() => void) | null } }) {
  const screen = useScreen({ type: "skill_profiles.snapshot" }, parseSkillProfiles);
  refresher.current = () => screen.refresh(true);
  const error = screen.error ? screen.error.message || screen.error.code : null;
  useEffect(() => onRead({ data: screen.data, error, loading: screen.loading }), [screen.data, error, screen.loading]);
  return null;
}

function Dot({ tone }: { tone: Tone }) {
  return <i className={tone === "idle" ? "ds-dot" : `ds-dot ds-dot-${tone}`} aria-hidden="true" />;
}

function Settings({ facts, profiles, profilesError, store, commands, run }: {
  facts: ConfigurationFacts;
  profiles: SkillProfilesSnapshot | null;
  profilesError: string | null;
  store: StoreFacts | null;
  commands: CommandDescriptor[] | null;
  run: Run;
}) {
  const { t, section } = useI18n();
  const [tab, setTab] = useState<Tab>("overview");
  const [param, setParam] = useState<string | null>(null);
  const draft: ConfigurationDraft = useConfigurationDraft(facts);
  const block = writeBlock(facts);
  const preview = facts.adapters.preview;
  const current = preview?.adapters.filter((item) => item.status === "current").length ?? 0;
  const profileCount = Object.keys((profiles?.config.document?.profiles as Record<string, unknown> | undefined) ?? {}).length;
  const profilesTone: Tone = !profiles ? "idle" : profiles.errors.length || profiles.config.problems.length ? "err" : profiles.lock.state === "synced" ? "ok" : profiles.config.exists ? "warn" : "idle";
  const standards = facts.standards;
  const standardsTone: Tone = !standards ? "idle" : standards.problems.length > 0 ? "err" : standards.exists ? "ok" : "idle";
  const changes = draft.changes.length;
  const apply = () => {
    const digests = Object.fromEntries(CONFIG_NAMES.map((name) => [name, facts.files[name].digest]));
    const summary = draft.changes.map((change) => `${"remove" in change ? "−" : "±"} ${change.file}: ${change.path.join(".")}`).join("\n");
    run("configuration-apply", { request: draftRequest(draft.changes, digests, "") }, summary);
  };
  const fileTone = (name: (typeof CONFIG_NAMES)[number]): Tone => (facts.files[name].error ? "err" : facts.files[name].exists ? "ok" : "warn");
  const tabs = [
    { id: "overview", label: t("Обзор") },
    {
      id: "adapters",
      label: t("Адаптеры"),
      badge: preview ? <><Dot tone={current === preview.adapters.length ? "ok" : "warn"} />{`${current}/${preview.adapters.length}`}</> : undefined,
    },
    {
      id: "parameters",
      label: t("Параметры"),
      badge: changes ? <><Dot tone="warn" />{t("{count} прав.", { count: changes })}</> : facts.wizard?.length ?? undefined,
    },
    { id: "skills", label: t("Профили скиллов"), badge: profiles ? <><Dot tone={profilesTone} />{profileCount}</> : undefined },
    { id: "standards", label: t("Стандарты"), badge: standards ? <Dot tone={standardsTone} /> : undefined },
    { id: "diff", label: t("Diff и версии"), badge: facts.versions?.length ?? 0 },
  ];
  const openParam = (key: string | null) => {
    setParam(key);
    setTab("parameters");
  };
  return (
    <>
      <div className="ds-tabs-bar">
        <PipeTabs id="settings" label={section("Configuration")} tabs={tabs} value={tab} onChange={(id) => setTab(id as Tab)} />
        <div className="ds-tabs-meta ds-cf-files" id="configuration-file-state">
          {CONFIG_NAMES.map((name) => (
            <Pill key={name} tone={fileTone(name)}>{name}</Pill>
          ))}
          <Pill tone={profilesTone}>skill-profiles.json</Pill>
          <Pill tone={standardsTone}>standards.json</Pill>
          {changes > 0 && <Pill tone="warn">{t("Черновик: {count}", { count: changes })}</Pill>}
        </div>
      </div>
      <TabPanel id="settings" tab="overview" value={tab} className="ds-tabpanel ds-cf-tab">
        <OverviewTab facts={facts} draft={draft} store={store} profiles={profiles} commands={commands} onParam={openParam} />
      </TabPanel>
      <TabPanel id="settings" tab="adapters" value={tab} className="ds-tabpanel ds-cf-tab">
        <AdaptersTab facts={facts} onRun={run} />
      </TabPanel>
      <TabPanel id="settings" tab="parameters" value={tab} className="ds-tabpanel ds-cf-tab">
        <ParametersTab facts={facts} draft={draft} selected={param} onSelect={setParam} blocked={block ?? draft.problem} onApply={apply} />
      </TabPanel>
      <TabPanel id="settings" tab="skills" value={tab} className="ds-tabpanel ds-cf-tab">
        <SkillProfilesTab key={profiles?.config.sha256 ?? "none"} facts={profiles} error={profilesError} onRun={run} />
      </TabPanel>
      <TabPanel id="settings" tab="standards" value={tab} className="ds-tabpanel ds-cf-tab">
        <StandardsTab key={standards?.sha256 ?? "none"} facts={standards} configFacts={facts} onRun={run} onOpenParam={openParam} />
      </TabPanel>
      <TabPanel id="settings" tab="diff" value={tab} className="ds-tabpanel ds-cf-tab">
        <DiffTab facts={facts} draft={draft} block={block} onRun={run} />
      </TabPanel>
    </>
  );
}

export function Configuration() {
  const { t } = useI18n();
  const screen = useScreen({ type: "configuration.snapshot" }, parseConfiguration);
  const [profiles, setProfiles] = useState<ProfilesRead>({ data: null, error: null, loading: false });
  const reloadProfiles = useRef<(() => void) | null>(null);
  const profilesStale = useRef(false);
  const commands = useSectionCommands();
  const facts = screen.data;
  // A refresh re-reads the skill profiles once the configuration snapshot has answered again.
  useEffect(() => {
    if (!facts || !profilesStale.current) return;
    profilesStale.current = false;
    reloadProfiles.current?.();
  }, [facts]);
  const [request, setRequest] = useState<RunRequest | null>(null);
  const run: Run = (command, values, reason) => setRequest({ command_id: command, values, nonce: Date.now(), reason: reason || undefined });
  // The draft is keyed by the digests it was read at: a written file starts afresh.
  const refresh = () => {
    profilesStale.current = true;
    screen.refresh(true);
  };
  const { snapshot } = useConsole();
  const store = snapshot?.store ?? null;
  const exportConfigs = () => {
    if (!facts) return;
    const body: Record<string, unknown> = Object.fromEntries(CONFIG_NAMES.map((name) => [name, facts.files[name].document]));
    if (profiles.data?.config.document) body["skill-profiles.json"] = profiles.data.config.document;
    if (facts.standards?.document) body["standards.json"] = facts.standards.document;
    downloadJson("harness-config.json", body);
  };

  return (
    <div className="ds-page ds-fit ds-cf-page" data-section="Configuration">
      <PageHeader
        title={t("Настройки")}
        subtitle={t("Конфигурация project.json, orchestration.json и skill-profiles.json: дерево схемы, живой код, адаптеры, профили скиллов ролей и безопасная запись.")}
        actions={
          <>
            {facts && (
              <span className="ds-head-note" id="configuration-cache" title={screen.cached ? t("Кэш") : t("Новый снимок")}>
                {t("Снимок {age} с назад", { age: Math.round(screen.ageSeconds ?? 0) })}
              </span>
            )}
            <RefreshButton id="configuration-refresh" className="ds-btn" loading={screen.loading || profiles.loading} onClick={refresh}>
              {" "}{t("Проверить")}
            </RefreshButton>
            <button className="ds-btn" type="button" disabled={!facts} onClick={exportConfigs}>
              <Icon name="download" className="ds-ic-sm" /> {t("Экспорт")}
            </button>
          </>
        }
      />

      <ScreenState screen={screen} noun="Настройки не получены" />
      {facts && <SkillProfilesSource onRead={setProfiles} refresher={reloadProfiles} />}

      {facts && (
        <>
          {facts.transaction_pending && (
            <div className="ds-alert ds-alert-warn" role="alert" id="configuration-pending">
              <span>{t(PENDING)}</span>
              <button className="ds-btn ds-btn-sm" type="button" data-run="configuration-recover" onClick={() => run("configuration-recover", {}, "")}>
                {t("Восстановить незавершённую запись")}
              </button>
            </div>
          )}
          {!facts.schema_installed && <p className="ds-alert ds-alert-err">{t(NO_SCHEMA)}</p>}
          <Settings
            facts={facts}
            profiles={profiles.data}
            profilesError={profiles.error}
            store={store}
            commands={commands}
            run={run}
          />
        </>
      )}

      <CommandPanel section="configuration" confirmAll listed={false} request={request} onJobDone={refresh} />
    </div>
  );
}
