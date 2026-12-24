/* Update Harness (#/update-harness), design v4 R3, variant 3: the top island with the versions,
   the drift and store pills, the CLI line of the chosen mode with «Обновить» and the three modes in
   one row; under it two islands, the files of the drift report with filter pills (left) and the
   selected file (right) with the pill tabs Изменения / Seed / Миграция store. Only facts of
   update_harness.snapshot are shown, the line counts of a file included (diff_stats). «Обновить»
   runs only through the CommandPanel of the job section `update`, and every run opens the
   confirmation first: cancelling it starts nothing. */
import { useEffect, useState } from "react";
import { CommandPanel } from "../commands/CommandPanel";
import type { RunRequest } from "../commands/CommandPanel";
import { PageHeader, RefreshButton, ScreenState } from "../ds";
import { useI18n } from "../i18n";
import { useServedRepo } from "../project/format";
import { useConsole } from "../useConsole";
import type { JobSummary } from "../ws/jobs";
import { useScreen } from "../screens/useScreen";
import { FileDetail } from "../update/FileDetail";
import type { FileTab } from "../update/FileDetail";
import { FileList } from "../update/FileList";
import { ModeStrip } from "../update/ModeStrip";
import type { StripPill } from "../update/ModeStrip";
import {
  MODES,
  MODE_CONSEQUENCES,
  SEED_MODE,
  conflictsText,
  diffFiles,
  discrepancies,
  driftCount,
  filterFiles,
  planReason,
  plural,
  renderVersions,
  seedFiles,
  stopWarning,
  unchangedFiles,
  updateCommand,
} from "../update/format";
import type { DiffFile, FileFilter, UpdateMode } from "../update/format";
import type { UpdateHarnessFacts } from "../ws/projectScreens";
import { parseUpdateHarness } from "../ws/projectScreens";
import type { Language } from "../i18n";

/** The update jobs of this console server: the list the server keeps for its own jobs. */
function useUpdateJobs(): JobSummary[] {
  const { client } = useConsole();
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  useEffect(() => {
    const ids = new Set<string>(MODES.map(([key]) => key));
    const stop = client.subscribeJobs((event) => {
      if (event.type === "jobs") setJobs(event.jobs.filter((job) => ids.has(job.command_id)));
      else if (event.type === "job" && ids.has(event.job.command_id)) {
        const { output: _output, ...summary } = event.job;
        setJobs((known) => [...known.filter((item) => item.id !== summary.id), summary]);
      }
    });
    client.listJobs();
    return stop;
  }, [client]);
  return jobs;
}

const PHASE_DOT: Readonly<Record<string, string>> = { completed: "ok", failed: "err", cancelled: "warn", running: "live" };
const PHASE_LABEL: Readonly<Record<string, string>> = { completed: "завершено", failed: "ошибка", cancelled: "отменено", running: "выполняется" };

/** The newest update job of this console in one quiet line; nothing before the first run. */
function LastRun() {
  const { t } = useI18n();
  const last = useUpdateJobs().at(-1) ?? null;
  if (!last) return null;
  return (
    <span className="ds-upd-last" id="update-result" data-phase={last.phase}>
      <i className={`ds-dot ds-dot-${PHASE_DOT[last.phase] ?? "idle"}`} aria-hidden="true" />
      {t("Последний запуск:")} <code>{last.command_id}</code> · {t(PHASE_LABEL[last.phase] ?? last.phase)}
      {last.returncode === null ? "" : ` · ${t("код")} ${last.returncode}`}
      {last.error ? ` · ${last.error}` : ""}
    </span>
  );
}

/** The pills next to the versions: the drift (conflicts first) and the store schema. */
function stripPills(facts: UpdateHarnessFacts, t: (text: string) => string, language: Language): StripPill[] {
  const drift = facts.drift;
  const total = discrepancies(drift);
  const conflicts = driftCount(drift?.conflict);
  const found = plural(language, total, ["расхождение", "расхождения", "расхождений"], ["difference", "differences"]);
  const pills: StripPill[] = [];
  if (!facts.state.installed) return pills;
  if (drift === null) pills.push({ dot: "err", text: t("Не удалось проверить дрейф") });
  else if (conflicts) pills.push({ dot: "err", text: `${conflictsText(conflicts, language)} · ${found}` });
  else if (total) pills.push({ dot: "warn", text: found });
  else pills.push({ dot: "ok", text: t("Расхождений нет") });
  if (facts.store || facts.store_target_schema !== null) {
    const ledgerPart = `Ledger format v${facts.store?.schema ?? "?"} → v${facts.store_target_schema ?? "?"}`;
    const text = facts.store?.db_schema != null ? `${ledgerPart} · DB v${facts.store.db_schema}` : ledgerPart;
    pills.push({ dot: "idle", text });
  }
  return pills;
}

export function UpdateHarness() {
  const { t, language } = useI18n();
  const screen = useScreen({ type: "update_harness.snapshot" }, parseUpdateHarness);
  const facts = screen.data;
  const repo = useServedRepo();
  const [mode, setMode] = useState<UpdateMode>("update");
  const [ticked, setTicked] = useState<string[]>([]);
  const [opened, setOpened] = useState<string | null>(null);
  const [filter, setFilter] = useState<FileFilter>("all");
  const [tab, setTab] = useState<FileTab>("diff");
  const [request, setRequest] = useState<RunRequest | null>(null);

  const drift = facts?.drift ?? null;
  const seeds = seedFiles(drift);
  const selected = seeds.filter((path) => ticked.includes(path));
  const files = diffFiles(drift);
  const visible = filterFiles(files, filter, seeds);
  const file = visible.find((item) => item.path === opened) ?? visible[0] ?? null;
  const command =
    mode === SEED_MODE && selected.length === 0
      ? `${updateCommand("update", repo ?? "<repo>", [])} --force-seed-file <${t("выберите файлы")}>`
      : updateCommand(mode, repo ?? "<repo>", mode === SEED_MODE ? selected : []);
  const reason = facts ? planReason(facts, mode, selected) : null;
  const versions = facts ? renderVersions(facts, t) : null;

  const run = () => {
    if (!facts || reason !== null) return;
    const warning = stopWarning(drift, mode, t, language);
    setRequest({
      command_id: mode,
      values: mode === SEED_MODE ? { paths: selected.join("\n") } : {},
      nonce: Date.now(),
      reason: [command, t(MODE_CONSEQUENCES[mode][0]), ...(warning ?? [])].join("\n"),
    });
  };
  const toggle = (path: string, on: boolean) =>
    setTicked(on ? [...ticked.filter((item) => item !== path), path] : ticked.filter((item) => item !== path));
  /** «Взять версию пакета»: a seed file is ticked for the seed mode, any other file needs the
      overwrite of the managed files. «Оставить мой файл»: the seed is unticked, or the normal mode
      keeps the local edits. */
  const take = (item: DiffFile) => {
    if (seeds.includes(item.path)) {
      setMode(SEED_MODE);
      toggle(item.path, true);
    } else setMode("update-force-managed");
  };
  const keep = (item: DiffFile) => {
    if (seeds.includes(item.path)) toggle(item.path, false);
    else setMode("update");
  };
  const select = (path: string) => {
    setOpened(path);
    setTab("diff");
  };
  const unchanged = facts?.state.installed && drift ? unchangedFiles(facts.state.managed_files, drift) : null;

  return (
    <div className="ds-page ds-fit" data-section="Update Harness">
      <PageHeader
        title={t("Обновление")}
        subtitle={t("Предпросмотр изменений в управляемых файлах · запуск только после подтверждения")}
        actions={
          <RefreshButton id="update-recheck" className="ds-btn" loading={screen.loading} onClick={() => screen.refresh(true)}>
            {" "}{t("Проверить заново")}
          </RefreshButton>
        }
      />

      <ScreenState screen={screen} noun="Состояние обновления не получено" />

      {facts && versions && (
        <>
          <ModeStrip
            title={
              versions.installed ? (
                <span className="ds-upd-versions" title={versions.rows.map(([label, value]) => `${label}: ${value}`).join(" · ")}>
                  {`${facts.state.installed_version} → ${facts.package_version}`}
                </span>
              ) : (
                <span className="ds-upd-versions">{versions.missing.join(" ")}</span>
              )
            }
            pills={stripPills(facts, t, language)}
            command={command}
            reason={reason}
            mode={mode}
            onMode={setMode}
            onRun={run}
            lastRun={<LastRun />}
          />
          <div className="ds-upd-grid">
            <FileList
              files={files}
              seeds={seeds}
              stats={facts.diff_stats}
              unchanged={unchanged}
              filter={filter}
              selected={file?.path ?? null}
              onFilter={setFilter}
              onSelect={select}
            />
            <FileDetail
              facts={facts}
              file={file}
              stat={file ? facts.diff_stats[file.path] : undefined}
              tab={tab}
              onTab={setTab}
              seeds={seeds}
              selected={selected}
              mode={mode}
              onMode={setMode}
              onToggle={toggle}
              onAll={setTicked}
              onKeep={keep}
              onTake={take}
            />
          </div>
        </>
      )}

      <div className="ds-legacy-island">
        <CommandPanel section="update" confirmAll listed={false} request={request} onJobDone={() => screen.refresh(true)} />
      </div>
    </div>
  );
}
