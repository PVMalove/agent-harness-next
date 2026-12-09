/* The file island of Update (design v4 R3): «Файлы» with the count and the unchanged files, the
   filter pills with the drift counts, and the files grouped by what the update does to them. A
   row is the status dot, the file name over its folder and the lines the update adds and removes
   (diff_stats of the snapshot); the list scrolls inside the island. */
import { useI18n } from "../i18n";
import type { DiffStat } from "../ws/projectScreens";
import { DIFF_KINDS, FILE_FILTERS, GROUP_LABELS, TONE_DOT, filterFiles, splitPath } from "./format";
import type { DiffFile, FileFilter } from "./format";

/** «+2 −1»: the lines a file gains and loses; nothing for a file without counts (a binary file). */
export const statText = (stat: DiffStat | undefined) => (stat ? `+${stat.added} −${stat.removed}` : "");

export function FileList({
  files,
  seeds,
  stats,
  unchanged,
  filter,
  selected,
  onFilter,
  onSelect,
}: {
  files: readonly DiffFile[];
  seeds: readonly string[];
  stats: Readonly<Record<string, DiffStat>>;
  /** The files the update leaves as they are; null when the report has no count. */
  unchanged: number | null;
  filter: FileFilter;
  selected: string | null;
  onFilter: (filter: FileFilter) => void;
  onSelect: (path: string) => void;
}) {
  const { t } = useI18n();
  const visible = filterFiles(files, filter, seeds);
  const groups = DIFF_KINDS.map(([field]) => [field, visible.filter((file) => file.field === field)] as const).filter(([, items]) => items.length > 0);
  const pills = FILE_FILTERS.map(([key, dot, label]) => [key, dot, label, filterFiles(files, key, seeds).length] as const).filter(([, , , count]) => count > 0);
  return (
    <section className="ds-panel ds-upd-files" id="update-diff" aria-label={t("Файлы")}>
      <div className="ds-upd-head">
        <h2 className="ds-upd-title">
          {t("Файлы")} <span className="ds-upd-pill">{visible.length}</span>
        </h2>
        {unchanged !== null && <span className="ds-upd-faint">{t("{count} без изменений", { count: unchanged })}</span>}
      </div>
      {files.length > 0 && (
        <div className="ds-upd-filters" role="group" aria-label={t("Фильтр файлов")}>
          <button type="button" className="ds-upd-fpill" aria-pressed={filter === "all"} data-filter="all" onClick={() => onFilter("all")}>
            {t("Все")} {files.length}
          </button>
          {pills.map(([key, dot, label, count]) => (
            <button key={key} type="button" className="ds-upd-fpill" aria-pressed={filter === key} data-filter={key} onClick={() => onFilter(key)}>
              <i className={`ds-dot ds-dot-${dot}`} aria-hidden="true" />
              {key === "seed" ? `${t(label)} ${count}` : (
                <>
                  <span className="ds-sr">{t(label)}</span>
                  {count}
                </>
              )}
            </button>
          ))}
        </div>
      )}
      <div className="ds-upd-list" data-scroll="list" role="region" tabIndex={0} aria-label={t("Список файлов")}>
        {files.length === 0 ? (
          <p className="ds-upd-none">{t("Расхождений нет: показывать нечего.")}</p>
        ) : (
          groups.map(([field, items]) => (
            <div className="ds-upd-group" key={field} data-kind={field}>
              <h3 className="ds-upd-group-label">{t(GROUP_LABELS[field] ?? field)}</h3>
              {items.map((file) => {
                const { name, dir } = splitPath(file.path);
                return (
                  <button
                    key={file.path}
                    type="button"
                    className="ds-upd-file"
                    data-path={file.path}
                    aria-pressed={file.path === selected}
                    title={file.path}
                    onClick={() => onSelect(file.path)}
                  >
                    <i className={`ds-dot ds-dot-${TONE_DOT[file.tone]}`} aria-hidden="true" />
                    <span className="ds-upd-file-main">
                      <b>{name}</b>
                      {dir && <small>{dir}</small>}
                    </span>
                    <span className="ds-upd-stat">{statText(stats[file.path])}</span>
                  </button>
                );
              })}
            </div>
          ))
        )}
      </div>
    </section>
  );
}
