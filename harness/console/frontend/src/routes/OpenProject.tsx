/* Project (#/open-project), design v4 R4: the «Схема внедрения» card (project → harness →
   capability → runtime → checks) over two pill tabs, «Проекты» (the default: the candidate list
   and the details of the selected one) and «Установка и состав» (the capability choice and the
   install plan with the quick checks). Every fact comes from open_project.snapshot or the Home
   snapshot of the same server; what they lack says «нет данных». The server is bound to one
   project and the page never asks it to switch: another project opens with its own command in a
   terminal, which the page only shows and copies. The only change the page can start is the
   installation into the served project, through the CommandPanel of the job section `setup`, and
   every run opens the confirmation first. The CommandPanel still sits in `.ds-legacy-island`. */
import { useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { PageHeader, PipeTabs, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { useCopy } from "../project/bits";
import { DEFAULT_CAPABILITY, STAGES, installCommand } from "../project/format";
import { InstallTab } from "../project/InstallTab";
import { ProjectsTab } from "../project/ProjectsTab";
import { RolloutScheme } from "../project/RolloutScheme";
import { useScreen } from "../screens/useScreen";
import { useConsole } from "../useConsole";
import { TabPanel } from "../views/Tabs";
import type { LocalJob } from "../ws/jobs";
import { parseOpenProject } from "../ws/projectScreens";
import type { OpenProjectFacts } from "../ws/projectScreens";

type Tab = "projects" | "install";

/** The capability shown first: the installed one with blockers known, else the default, else the
    first the server lists. */
function firstCapability(facts: OpenProjectFacts): string {
  const known = Object.keys(facts.blockers);
  const installed = facts.target?.capabilities.find((name) => known.includes(name));
  return installed ?? (known.includes(DEFAULT_CAPABILITY) ? DEFAULT_CAPABILITY : (known[0] ?? DEFAULT_CAPABILITY));
}

export function OpenProject() {
  const { t, plural } = useI18n();
  const { snapshot: home, client } = useConsole();
  const screen = useScreen({ type: "open_project.snapshot" }, parseOpenProject);
  const facts = screen.data;
  const [tab, setTab] = useState<Tab>("projects");
  const [online, setOnline] = useState(false);
  const [capability, setCapability] = useState<string | null>(null);
  const [copied, copy] = useCopy();
  const [request, setRequest] = useState<RunRequest | null>(null);
  const [installed, setInstalled] = useState(false);

  const target = facts?.target ?? null;
  const chosen = facts ? (capability !== null && capability in facts.blockers ? capability : firstCapability(facts)) : DEFAULT_CAPABILITY;
  const blocked = facts?.blockers[chosen] ?? [];
  // The TUI wizard stage the project is at: chosen, checked, installed.
  const stage = target === null ? 0 : installed ? 3 : 1;
  const harness = home?.harness ?? null;

  const mode = (next: boolean) => {
    setOnline(next);
    client.requestHome({ force: true, online: next });
  };
  const install = () => {
    if (!target || blocked.length) return;
    setRequest({
      command_id: `setup-${target.action}`,
      values: { capability: chosen },
      nonce: Date.now(),
      reason: `${installCommand(target, chosen)}\n${t("Перезаписывает только управляемые файлы Harness.")}`,
    });
  };
  const onJobDone = (job: LocalJob) => {
    if (job.phase === "completed" && job.returncode === 0) setInstalled(true);
    screen.refresh(true);
  };

  return (
    <div className="ds-page ds-fit" data-section="Open project">
      <PageHeader
        title={t("Проект")}
        subtitle={t("Сервер обслуживает один проект · другой открывается отдельной командой в терминале")}
        actions={
          facts ? (
            <span className="ds-op-pill ds-op-served" id="open-project-served" title={facts.repo}>
              <span className={target ? "ds-dot ds-dot-ok" : "ds-dot ds-dot-err"} aria-hidden="true" />
              <span className="ds-op-served-path">{facts.repo}</span>
              {harness?.installed ? ` · ${harness.installed_version} · ${plural(harness.skills, ["скилл", "скилла", "скиллов"], ["skill", "skills"])}` : ` · ${t("Harness не установлен")}`}
            </span>
          ) : undefined
        }
      />

      <ScreenState screen={screen} noun="Состояние проекта не получено" />

      {facts && (
        <>
          <RolloutScheme facts={facts} home={home} chosen={chosen} blocked={blocked.length} />
          <div className="ds-tabs-bar" id="open-project-tabs">
            <PipeTabs
              id="open-project"
              label={t("Проект")}
              value={tab}
              onChange={(id) => setTab(id as Tab)}
              tabs={[
                { id: "projects", label: t("Проекты"), badge: facts.candidates.length },
                { id: "install", label: t("Установка и состав") },
              ]}
            />
            <span className="ds-tabs-meta" id="open-project-stage" title={t(STAGES[stage]!)}>
              {t("Этап внедрения: {current} из {total}", { current: stage + 1, total: STAGES.length })}
            </span>
          </div>
          <TabPanel id="open-project" tab="projects" value={tab} className="ds-tabpanel" keepMounted>
            <ProjectsTab facts={facts} home={home} copied={copied} onCopy={copy} onInstall={() => setTab("install")} />
          </TabPanel>
          <TabPanel id="open-project" tab="install" value={tab} className="ds-tabpanel" keepMounted>
            <InstallTab facts={facts} home={home} chosen={chosen} onChoose={setCapability} online={online} onMode={mode} copied={copied} onCopy={copy} onInstall={install} />
          </TabPanel>
        </>
      )}

      <div className="ds-legacy-island">
        <CommandPanel section="setup" confirmAll listed={false} request={request} onJobDone={onJobDone} />
      </div>
    </div>
  );
}
