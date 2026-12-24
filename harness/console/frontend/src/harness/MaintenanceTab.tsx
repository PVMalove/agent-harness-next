/* «Обслуживание и команды» of the Harness page (v4 R10): the soft and hard cleanup plans of
   harness.maintenance with their server-computed sizes, categories, paths and skips, the worktree
   facts, and the catalog of the harness job section. Nothing runs here: cleaning, removing a
   worktree and every catalog command are asked of the page's CommandPanel, whose dialog shows the
   server's confirmation and binds a cleanup to the digest of the plan shown here. */
import type { ReactNode } from "react";
import { useState } from "react";
import { Panel } from "../ds";
import { Icon } from "../icons";
import { reasonText, useI18n } from "../i18n";
import type { CommandDescriptor } from "../ws/jobs";
import type { MaintenanceFacts } from "../ws/screens";
import { Pill } from "./OverviewTab";
import { baseName, formatSize } from "./format";
import { CATEGORIES, category, categoryTone, classWord, commandTone, projectPath } from "./model";
import type { Category } from "./model";

export type Mode = "soft" | "hard";
export const APPLY: Readonly<Record<Mode, string>> = { soft: "cleanup-apply", hard: "cleanup-hard-apply" };

function CleanupPanel({ facts, error, mode, onMode, onClean, onRemove }: {
  facts: MaintenanceFacts | null;
  error: string | null;
  mode: Mode;
  onMode: (mode: Mode) => void;
  onClean: (mode: Mode) => void;
  onRemove: (path: string) => void;
}) {
  const { t, language, plural } = useI18n();
  const [paths, setPaths] = useState(true);
  const view = facts?.maintenance ?? null;
  const failure = error ?? (facts?.error || null);
  const plan = view ? view[mode] : null;
  const sizes = new Map((view?.tree_sizes ?? []).map((entry) => [entry.path, entry.size]));
  const removable = view ? view.worktrees.filter((tree) => tree.reason === "").length : 0;
  const root = plan?.plan.root ?? "";
  const categories = plan ? Object.entries(plan.categories) : [];
  const total = plan?.total.bytes ?? 0;
  return (
    <Panel
      id="harness-maintenance"
      className="ds-hx-panel"
      fill
      title={t("Обслуживание · очистка и worktree")}
      actions={
        <span className="ds-hx-seg" role="group" aria-label={t("Режим плана очистки")}>
          {(["soft", "hard"] as const).map((item) => (
            <button key={item} type="button" aria-pressed={mode === item} disabled={!view} onClick={() => onMode(item)}>
              {item === "soft" ? "Soft" : "Hard"}{view ? ` · ${formatSize(view[item].total.bytes)}` : ""}
            </button>
          ))}
        </span>
      }
    >
      {failure ? <p className="ds-alert ds-alert-err" role="alert">{t("Ошибка плана очистки: ")}{failure}</p>
        : !plan || !view ? <p className="ds-hx-faint">{t("Статистика считается…")}</p>
        : (
          <div className="ds-hx-plan" id="harness-plan-box" data-mode={mode}>
            <div className="ds-hx-plan-head">
              <span>
                <b id="harness-plan-size">{formatSize(plan.total.bytes)}</b>
                <span className="ds-hx-muted"> · {t("{count} файлов", { count: plan.total.files })} · {t("{count} объектов", { count: plan.items })} · {t("пропущено {count}", { count: plan.plan.skipped.length })}</span>
              </span>
              <span className="ds-hx-actions">
                <button type="button" className="ds-btn ds-btn-sm" aria-expanded={paths} onClick={() => setPaths(!paths)}>
                  {paths ? t("Скрыть пути") : t("План путей")}
                </button>
                <button type="button" className={mode === "hard" ? "ds-btn ds-btn-sm ds-hx-btn-err" : "ds-btn ds-btn-sm ds-btn-primary"} disabled={plan.items === 0} onClick={() => onClean(mode)}>
                  {t("Очистить ({mode})…", { mode })}
                </button>
              </span>
            </div>
            <div className="ds-hx-cat-bar" aria-hidden="true">
              {categories.map(([name, size]) => (
                <span key={name} className={`ds-hx-cat ds-hx-cat-${categoryTone(name)}`} style={{ width: `${total > 0 ? (size.bytes / total) * 100 : 0}%` }} title={`${name}: ${formatSize(size.bytes)}`} />
              ))}
            </div>
            <ul className="ds-hx-cat-legend" aria-label={t("Категории плана")}>
              {plan.items === 0 && <li>{t("Временных файлов нет")}</li>}
              {categories.map(([name, size]) => (
                <li key={name}><i className={`ds-hx-swatch ds-hx-cat-${categoryTone(name)}`} aria-hidden="true" />{name} {formatSize(size.bytes)}</li>
              ))}
            </ul>
            {paths ? (
              <div className="ds-hx-paths" id="harness-plan" data-scroll="list" tabIndex={0} role="region" aria-label={t("План путей")}>
                {plan.plan.remove.map((item) => (
                  <div key={`${item.kind}:${item.path}`} title={item.path}><span className="ds-hx-remove">− {item.kind}</span> {projectPath(item.path, root)}</div>
                ))}
                {plan.plan.skipped.map((item) => (
                  <div key={`skip:${item.path}`} className="ds-hx-faint" title={item.path}>○ {projectPath(item.path, root)} ({reasonText(language, item.reason)})</div>
                ))}
                {plan.plan.remove.length === 0 && plan.plan.skipped.length === 0 && <div>{t("Временных файлов нет")}</div>}
              </div>
            ) : (
              <div className="ds-hx-mono ds-hx-faint" id="harness-plan-digest">
                {t("digest плана")}: {plan.digest.slice(0, 12)}… · min_age: {t("{count} ч", { count: plan.plan.min_age_hours })} · {t("активные batch защищены")}
              </div>
            )}
          </div>
        )}
      <div className="ds-hx-section ds-hx-bottom ds-hx-trees">
        <div className="ds-hx-section-head">
          <span className="ds-hx-label" id="worktree-count">
            Worktree · {view ? view.worktrees.length : "…"}{view && !view.worktree_error ? ` (${t("можно удалить")}: ${removable})` : ""}
          </span>
          {root && <span className="ds-hx-mono ds-hx-faint">{projectPath(root, root)}/.sandboxes/worktrees</span>}
        </div>
        {!view ? null : view.worktree_error ? <p className="ds-hx-faint">{reasonText(language, view.worktree_error)}</p> : (
          <ul className="ds-hx-rows ds-hx-tree-list" data-scroll="list">
            {view.worktrees.map((tree) => {
              const size = sizes.get(tree.path);
              const name = baseName(tree.path);
              const facts = [`dirty: ${tree.dirty ?? "?"}`, size ? `${formatSize(size.bytes)} · ${plural(size.files, ["файл", "файла", "файлов"], ["file", "files"])}` : null, reasonText(language, tree.reason)];
              return (
                <li className="ds-hx-tree" key={tree.path} data-worktree={tree.path} title={tree.path}>
                  <span className="ds-hx-item-main">
                    <span><b className="ds-hx-mono">{name}</b>{tree.branch && <span className="ds-hx-mono ds-hx-faint"> · {tree.branch}</span>}</span>
                    <small>{facts.filter(Boolean).join(" · ")}</small>
                  </span>
                  <button
                    className="ds-btn ds-btn-sm"
                    type="button"
                    disabled={tree.reason !== ""}
                    aria-label={`${tree.reason === "" ? t("Удалить…") : t("Защищён")} ${name}`}
                    title={tree.reason ? reasonText(language, tree.reason) : undefined}
                    onClick={() => onRemove(tree.path)}
                  >
                    {tree.reason === "" ? t("Удалить…") : t("Защищён")}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </Panel>
  );
}

function CatalogPanel({ commands, query, filter, onQuery, onFilter, blocked, onRun, jobs }: {
  commands: CommandDescriptor[] | null;
  query: string;
  filter: Category | "all";
  onQuery: (query: string) => void;
  onFilter: (filter: Category | "all") => void;
  /** Why a command cannot run from its row, or null. */
  blocked: (command: CommandDescriptor) => string | null;
  onRun: (command: CommandDescriptor) => void;
  jobs: ReactNode;
}) {
  const { t } = useI18n();
  const all = commands ?? [];
  const needle = query.trim().toLowerCase();
  const shown = all.filter((command) =>
    (filter === "all" || category(command.command_id) === filter) &&
    (!needle || command.command_id.toLowerCase().includes(needle) || t(command.title).toLowerCase().includes(needle)));
  const count = (id: Category) => all.filter((command) => category(command.command_id) === id).length;
  return (
    <Panel
      id="harness-commands"
      className="ds-hx-panel"
      fill
      title={t("Каталог команд Harness")}
      meta={<span className="ds-hx-mono" id="harness-commands-count">{commands === null ? <span className="ds-hx-faint">{t("Загрузка каталога команд…")}</span> : t("{shown} из {total} · job сервера", { shown: shown.length, total: all.length })}</span>}
    >
      <div className="ds-hx-chips" role="group" aria-label={t("Группы команд")}>
        <button type="button" aria-pressed={filter === "all"} onClick={() => onFilter("all")}>{t("Все")} {all.length}</button>
        {CATEGORIES.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={filter === id} onClick={() => onFilter(id)}>{t(label)} {count(id)}</button>
        ))}
      </div>
      <label className="ds-search ds-hx-search">
        <Icon name="search" className="ds-ic-sm" />
        <input
          id="harness-command-query"
          className="ds-input"
          type="search"
          value={query}
          placeholder={t("Найти команду (cleanup, diff, ledger, health…)")}
          aria-label={t("Найти команду")}
          onChange={(event) => onQuery(event.target.value)}
        />
      </label>
      <ul className="ds-hx-rows ds-hx-command-list" data-scroll="list" tabIndex={0} aria-label={t("Каталог команд Harness")}>
        {commands !== null && shown.length === 0 && <li className="ds-hx-faint">{t("Команд по фильтру нет")}</li>}
        {shown.map((command) => {
          const reason = blocked(command);
          const tone = commandTone(command);
          return (
            <li className={command.available ? "ds-hx-command" : "ds-hx-command ds-hx-unavailable"} key={command.command_id} data-command={command.command_id}>
              <span className="ds-hx-item-main">
                <b className="ds-hx-mono">{command.command_id}</b>
                <small title={reason ?? t(command.title)}>{reason ?? t(command.title)}</small>
              </span>
              <Pill tone={tone}>{command.available ? classWord(t(command.reversibility_label)) : t("недоступно")}</Pill>
              <button
                type="button"
                className={command.needs_confirmation ? "ds-btn ds-btn-sm" : "ds-btn ds-btn-sm ds-btn-ghost"}
                disabled={reason !== null}
                aria-label={`${t("Запустить")} ${command.command_id}`}
                onClick={() => onRun(command)}
              >
                {t("Запустить")}
              </button>
            </li>
          );
        })}
      </ul>
      {jobs}
    </Panel>
  );
}

export function MaintenanceTab(props: {
  facts: MaintenanceFacts | null;
  error: string | null;
  mode: Mode;
  onMode: (mode: Mode) => void;
  onClean: (mode: Mode) => void;
  onRemove: (path: string) => void;
  commands: CommandDescriptor[] | null;
  query: string;
  filter: Category | "all";
  onQuery: (query: string) => void;
  onFilter: (filter: Category | "all") => void;
  blocked: (command: CommandDescriptor) => string | null;
  onRun: (command: CommandDescriptor) => void;
  jobs: ReactNode;
}) {
  return (
    <div className="ds-hx-split">
      <CleanupPanel facts={props.facts} error={props.error} mode={props.mode} onMode={props.onMode} onClean={props.onClean} onRemove={props.onRemove} />
      <CatalogPanel
        commands={props.commands}
        query={props.query}
        filter={props.filter}
        onQuery={props.onQuery}
        onFilter={props.onFilter}
        blocked={props.blocked}
        onRun={props.onRun}
        jobs={props.jobs}
      />
    </div>
  );
}
