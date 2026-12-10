/* The selected file island of Update (design v4 R3): the status dot and the path, what the update
   does to the file, its line counts, and the pill tabs «Изменения» (the unified diff of
   update_harness.diff, read only for the open file, with the decision strip under it), «Seed» (the
   seed files of the seed mode) and «Миграция store» (the runtime-store plan from the store facts;
   the console never migrates). */
import { Loading, PipeTabs, Switch } from "../ds";
import { useI18n } from "../i18n";
import { useScreen } from "../screens/useScreen";
import { TabPanel } from "../views/Tabs";
import type { DiffStat, UpdateHarnessFacts } from "../ws/projectScreens";
import { parseUpdateDiff } from "../ws/projectScreens";
import { statText } from "./FileList";
import { SEED_MODE, TONE_DOT, diffText, migrationSteps } from "./format";
import type { DiffFile, Dot, MigrationState, UpdateMode } from "./format";

export type FileTab = "diff" | "seed" | "migration";

const lineClass = (line: string) =>
  line.startsWith("+") && !line.startsWith("+++")
    ? "ds-upd-line ds-upd-add"
    : line.startsWith("-") && !line.startsWith("---")
      ? "ds-upd-line ds-upd-del"
      : line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")
        ? "ds-upd-line ds-upd-hunk"
        : "ds-upd-line";

/** One file's diff, read when it is mounted (the open file). */
function DiffBox({ file }: { file: DiffFile }) {
  const { t, language } = useI18n();
  const screen = useScreen({ type: "update_harness.diff", params: { path: file.path } }, parseUpdateDiff);
  const text = screen.data ? diffText(screen.data.text, language).replace(/\n$/, "") : "";
  if (screen.error) {
    return (
      <p className="ds-alert ds-alert-err" role="alert">
        {t("diff недоступен:")} {screen.error.message || screen.error.code}
      </p>
    );
  }
  return (
    <pre className="ds-upd-diff" data-scroll="text" tabIndex={0} aria-label={t("Изменения файла")}>
      {!screen.data ? (
        <span className="ds-upd-line ds-upd-hunk"><Loading inline label={t("загружается…")} /></span>
      ) : text ? (
        text.split("\n").map((line, index) => (
          <span key={index} className={lineClass(line)}>
            {line}
            {"\n"}
          </span>
        ))
      ) : (
        <span className="ds-upd-line ds-upd-hunk">{t("Файл уже совпадает с тем, что запишет обновление.")}</span>
      )}
    </pre>
  );
}

const STEP_DOT: Readonly<Record<MigrationState, Dot>> = { pending: "idle", done: "ok", nodata: "idle", after: "ok" };
const STEP_LABEL: Readonly<Record<MigrationState, string>> = { pending: "ожидает", done: "выполнено", nodata: "нет данных", after: "после" };

/** «Миграция store»: the four steps and the store facts. */
function MigrationTab({ facts }: { facts: UpdateHarnessFacts }) {
  const { t, plural } = useI18n();
  const store = facts.store;
  const none = t("нет данных");
  const migrated = store?.authority === "runtime-store";
  const rows: [string, string][] = [
    ["Authority", store ? (migrated ? store.authority : `${store.authority} → runtime-store`) : none],
    ["Generation", store?.generation ?? none],
    ["Audit records", store && store.audit_records !== null ? plural(store.audit_records, ["запись", "записи", "записей"], ["record", "records"]) : none],
  ];
  return (
    <div className="ds-upd-tab" id="update-migration" data-scroll="list" tabIndex={0} role="region" aria-label={t("Миграция")}>
      <ol className="ds-upd-steps">
        {migrationSteps(store, facts.store_target_schema, t).map((step) => (
          <li className="ds-upd-step" key={step.num} data-state={step.state}>
            <span>
              <b>
                {step.num} · {step.title}
              </b>
              <small>{step.caption}</small>
            </span>
            <span className="ds-upd-pill">
              <i className={`ds-dot ds-dot-${STEP_DOT[step.state]}`} aria-hidden="true" />
              {t(STEP_LABEL[step.state])}
            </span>
          </li>
        ))}
      </ol>
      <dl className="ds-upd-kv">
        {rows.map(([label, value]) => (
          <div className="ds-upd-kv-row" key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="ds-upd-foot">
        {store?.reason ? `${none} · ${store.reason}. ` : ""}
        {t("Миграцию выполняет координатор")} (<code>ledger migrate</code>){t("; консоль только показывает план и не мигрирует store.")}
      </p>
    </div>
  );
}

/** «Seed»: the seed files with a switch each; only the seed mode may tick them. */
function SeedTab({ seeds, selected, mode, onMode, onToggle, onAll }: {
  seeds: readonly string[];
  selected: readonly string[];
  mode: UpdateMode;
  onMode: (mode: UpdateMode) => void;
  onToggle: (path: string, on: boolean) => void;
  onAll: (paths: string[]) => void;
}) {
  const { t } = useI18n();
  const locked = mode !== SEED_MODE;
  return (
    <div className="ds-upd-tab" id="update-seeds" data-scroll="list">
      {locked && (
        <div className="ds-upd-note" id="update-seed-locked">
          <b>{t("Seed-режим не активен")}</b>
          {t("Seed-файлы перезаписывает только выборочный режим.")}
          <button type="button" className="ds-btn ds-btn-sm" onClick={() => onMode(SEED_MODE)}>
            {t("Включить режим Seed")}
          </button>
        </div>
      )}
      <div className="ds-upd-seed-bar">
        <span id="update-seed-count">{t("Отмечено {ticked} из {total}", { ticked: selected.length, total: seeds.length })}</span>
        <span className="ds-upd-seed-actions">
          <button className="ds-btn ds-btn-sm ds-btn-ghost" type="button" disabled={locked} onClick={() => onAll([...seeds])}>
            {t("Выбрать все")}
          </button>
          <button className="ds-btn ds-btn-sm ds-btn-ghost" type="button" disabled={locked} onClick={() => onAll([])}>
            {t("Снять")}
          </button>
        </span>
      </div>
      {seeds.length === 0 ? (
        <p className="ds-upd-faint">{t("Seed-файлы совпадают с шаблоном — перезаписывать нечего.")}</p>
      ) : (
        <ul className="ds-upd-seeds">
          {seeds.map((path) => (
            <li className="ds-upd-seed" key={path}>
              <code>{path}</code>
              <Switch checked={selected.includes(path)} onChange={(next) => onToggle(path, next)} label={path} disabled={locked} describedBy="update-seed-locked" />
            </li>
          ))}
        </ul>
      )}
      <p className="ds-upd-foot">{t("Отмеченные seed-файлы будут перезаписаны эталоном пакета; локальные правки в них пропадут.")}</p>
    </div>
  );
}

export function FileDetail({
  facts,
  file,
  stat,
  tab,
  onTab,
  seeds,
  selected,
  mode,
  onMode,
  onToggle,
  onAll,
  onKeep,
  onTake,
}: {
  facts: UpdateHarnessFacts;
  file: DiffFile | null;
  stat: DiffStat | undefined;
  tab: FileTab;
  onTab: (tab: FileTab) => void;
  seeds: readonly string[];
  selected: readonly string[];
  mode: UpdateMode;
  onMode: (mode: UpdateMode) => void;
  onToggle: (path: string, on: boolean) => void;
  onAll: (paths: string[]) => void;
  onKeep: (file: DiffFile) => void;
  onTake: (file: DiffFile) => void;
}) {
  const { t } = useI18n();
  const isSeed = file !== null && seeds.includes(file.path);
  const decide = file !== null && (file.field === "conflict" || file.field === "local_changed" || isSeed);
  return (
    <section className="ds-panel ds-upd-detail" id="update-diff-view" aria-label={t("Файл")}>
      <div className="ds-upd-head">
        <div className="ds-upd-head-main">
          <h2 className="ds-upd-title">
            {file ? (
              <>
                <i className={`ds-dot ds-dot-${TONE_DOT[file.tone]}`} aria-hidden="true" />
                <code>{file.path}</code>
              </>
            ) : (
              t("Файл")
            )}
          </h2>
          <p className="ds-upd-meaning">{file ? t(file.meaning) : t("Выберите файл, чтобы увидеть его изменения.")}</p>
        </div>
        {stat && <span className="ds-upd-pill ds-upd-pill-mono">{statText(stat)}</span>}
      </div>
      <PipeTabs
        id="update-file"
        label={t("Файл")}
        value={tab}
        onChange={(id) => onTab(id as FileTab)}
        tabs={[
          { id: "diff", label: t("Изменения") },
          { id: "seed", label: "Seed", badge: `${selected.length}/${seeds.length}` },
          { id: "migration", label: t("Миграция store") },
        ]}
      />
      <TabPanel id="update-file" tab="diff" value={tab} className="ds-upd-panel">
        {file ? <DiffBox key={file.path} file={file} /> : <p className="ds-upd-none">{t("Расхождений нет: показывать нечего.")}</p>}
        {file && decide && (
          <div className="ds-upd-resolve" id="update-decision">
            <span>
              <b>{t("Решение для файла:")}</b> {isSeed ? t("выберите, перезаписать ли seed-шаблоном") : t("выберите стратегию для локальных правок")}
            </span>
            <span className="ds-upd-resolve-actions">
              <button type="button" className="ds-btn ds-btn-sm" onClick={() => onKeep(file)}>
                {t("Оставить мой файл")}
              </button>
              <button type="button" className="ds-btn ds-btn-sm ds-btn-primary" onClick={() => onTake(file)}>
                {t("Взять версию пакета")}
              </button>
            </span>
          </div>
        )}
      </TabPanel>
      <TabPanel id="update-file" tab="seed" value={tab} className="ds-upd-panel">
        <SeedTab seeds={seeds} selected={selected} mode={mode} onMode={onMode} onToggle={onToggle} onAll={onAll} />
      </TabPanel>
      <TabPanel id="update-file" tab="migration" value={tab} className="ds-upd-panel">
        <MigrationTab facts={facts} />
      </TabPanel>
    </section>
  );
}
