/* The «Проекты» tab of the v4 Project screen: the candidate list with the local path check at its
   foot, and the details of the selected candidate. The served project's facts come from its Home
   and Open Project snapshots; another candidate shows the cheap facts its files give (HEAD, the
   lock version, the declared tracker, the origin remote, a worktree mark) and says that its checks
   are not read. The server never switches project: another one opens with its own command, which
   the page only shows and copies. A typed path is turned into that command in the browser. */
import { useState } from "react";
import { Panel, RefreshButton } from "../ds";
import { useI18n } from "../i18n";
import type { HomeSnapshot } from "../ws/types";
import type { Candidate, OpenProjectFacts } from "../ws/projectScreens";
import { CopyBox, Dot } from "./bits";
import type { DotTone } from "./bits";
import { openCommand, pathStatus, projectName } from "./format";
import { TRACKER_NAME } from "./RolloutScheme";

type Copy = (text: string) => Promise<boolean>;

/** The list mark of a candidate: open here, harness installed, or not installed. */
function candidateMark(item: Candidate): [DotTone, string] {
  if (item.current) return ["ok", "Открыт"];
  return item.installed ? ["idle", "Harness есть"] : ["warn", "Не установлен"];
}

function ProjectList({ candidates, shown, onSelect, copied, onCopy }: { candidates: Candidate[]; shown: Candidate | null; onSelect: (path: string) => void; copied: string; onCopy: Copy }) {
  const { t } = useI18n();
  const [path, setPath] = useState("");
  const [checked, setChecked] = useState("");
  const typed = path.trim();
  return (
    <Panel
      title={t("Проекты")}
      id="open-project-list"
      className="ds-op-list"
      count={t("{count} найдено", { count: candidates.length })}
      meta={t("один проект на сервер")}
      fill
      scroll="list"
      label={t("Проекты")}
    >
      <div className="ds-op-rows" role="listbox" aria-label={t("Проекты")}>
        {candidates.length === 0 && <p className="ds-empty">{t("Проектов для открытия не найдено")}</p>}
        {candidates.map((item) => {
          const [tone, mark] = candidateMark(item);
          return (
            <button
              key={item.path}
              type="button"
              role="option"
              aria-selected={item.path === shown?.path}
              className="ds-op-row"
              data-path={item.path}
              onClick={() => onSelect(item.path)}
            >
              <Dot tone={tone} label={t(mark)} />
              <span className="ds-op-row-main">
                <b>{projectName(item.path)}</b>
                <code title={item.path}>{item.path}</code>
              </span>
              <span className="ds-op-pill" aria-hidden="true">{t(mark)}</span>
            </button>
          );
        })}
      </div>
      <div className="ds-op-foot ds-op-path" id="open-project-path">
        <div className="ds-op-foot-head">
          <b>{t("Другой локальный путь")}</b>
          <span>{t("без чтения Git")}</span>
        </div>
        <div className="ds-op-path-row">
          <input
            className="ds-input"
            aria-label={t("Путь к локальному Git-проекту")}
            value={path}
            placeholder="/home/…/project"
            onChange={(event) => {
              setPath(event.target.value);
              setChecked("");
            }}
          />
          <RefreshButton className="ds-btn ds-btn-sm" loading={false} onClick={() => setChecked(t(pathStatus(path)))}>
            {" "}{t("Проверить")}
          </RefreshButton>
        </div>
        {typed && <CopyBox command={openCommand(typed)} id="open-project-path-command" copyId="open-project-path-copy" copied={copied} onCopy={onCopy} />}
        <span className="ds-op-hint" id="open-project-path-status" role="status">
          {checked}
        </span>
      </div>
    </Panel>
  );
}

interface Check {
  label: string;
  tone: DotTone;
  text: string;
}

/** HEAD of a candidate as its files give it: the branch (or "detached") and the short commit. */
function headText(item: Candidate, t: (text: string) => string): string | null {
  if (item.branch === null && item.commit === null) return null;
  return [item.branch ?? t("detached HEAD"), item.commit].filter(Boolean).join(" · ");
}

/** The tracker pill: the declared tracker with the origin remote, or a worktree mark. */
export function trackerText(item: Candidate, tracker: string, t: (text: string) => string): string {
  if (item.worktree) return t("Git worktree");
  const name = tracker ? (TRACKER_NAME[tracker] ?? tracker) : "";
  if (name && item.remote) return `${name} (${item.remote})`;
  return name || item.remote;
}

/** The check rows of the details: five facts of the served project, or the file facts of a listed one. */
function checksOf(item: Candidate, facts: OpenProjectFacts, home: HomeSnapshot | null, t: (text: string, values?: Record<string, string | number>) => string, skills: (n: number) => string): Check[] {
  if (!item.current) {
    const head = headText(item, t);
    return [
      { label: "Git repository", tone: head ? "ok" : "idle", text: head ? `${item.path} · ${head}` : t("HEAD не прочитан") },
      {
        label: "Harness config",
        tone: item.installed ? "ok" : "warn",
        text: item.installed ? [t("Harness установлен"), item.version].filter(Boolean).join(" · ") : t("Harness не установлен"),
      },
      { label: t("Состояние и проверки"), tone: "idle", text: t("снимок читает только проект текущего сервера") },
    ];
  }
  const target = facts.target;
  const install = home?.harness ?? null;
  const drift = home?.drift_counts ?? null;
  const branch = home?.project?.branch ?? headText(item, t);
  return [
    { label: "Git repository", tone: target ? "ok" : "err", text: target ? (branch ? `${item.path} · ${branch}` : item.path) : t(facts.error || "путь не является Git-репозиторием") },
    {
      label: "Harness config",
      tone: item.installed ? "ok" : "warn",
      text: item.installed ? (install?.installed ? `${t(".harness/project.json найден")} · ${install.installed_version}` : t(".harness/project.json найден")) : t("Harness не установлен"),
    },
    { label: "Capability", tone: install?.capability_names.length ? "ok" : "idle", text: install?.capability_names.join(", ") || t("нет данных") },
    {
      label: "Skills snapshot",
      tone: drift === null || install === null ? "idle" : drift.total ? "warn" : "ok",
      text: install && drift ? `${skills(install.skills)} · drift ${drift.total}` : t("нет данных · дрейф не прочитан"),
    },
    {
      label: t("Локальные правки"),
      tone: drift === null ? "idle" : drift.local_changed ? "warn" : "ok",
      text: drift === null ? t("нет данных · дрейф не прочитан") : drift.local_changed ? t("{n} файлов с локальными правками", { n: drift.local_changed }) : t("нет локальных правок"),
    },
  ];
}

function ProjectDetail({ item, facts, home, copied, onCopy, onInstall }: { item: Candidate; facts: OpenProjectFacts; home: HomeSnapshot | null; copied: string; onCopy: Copy; onInstall: () => void }) {
  const { t, plural } = useI18n();
  const tracker = trackerText(item, item.current ? home?.project?.tracker || item.tracker : item.tracker, t);
  const checks = checksOf(item, facts, home, t, (n) => plural(n, ["скилл", "скилла", "скиллов"], ["skill", "skills"]));
  const name = projectName(item.path);
  return (
    <Panel
      id="open-project-detail"
      className="ds-op-detail"
      label={name}
      fill
      scroll="text"
      title={
        <>
          <span className="ds-op-detail-name">{name}</span>
          <span className="ds-op-pill" data-on={item.current}>
            <Dot tone={item.current ? "ok" : "idle"} label="" />
            {t(item.current ? "Открыт" : "Не открыт")}
          </span>
          <code className="ds-op-detail-path" title={item.path}>{item.path}</code>
        </>
      }
      actions={tracker ? <span className="ds-op-pill" id="open-project-tracker">{tracker}</span> : undefined}
    >
      <ul className="ds-op-checks" id="open-project-detail-checks">
        {checks.map((check) => (
          <li className="ds-op-check" data-tone={check.tone} key={check.label}>
            <Dot tone={check.tone} />
            <span>
              <b>{check.label}</b>
              <small>{check.text}</small>
            </span>
          </li>
        ))}
      </ul>
      {item.current ? (
        <div className="ds-op-foot ds-op-foot-row">
          <span className="ds-op-foot-text">{t("Этот проект уже обслуживается текущей консолью.")}</span>
          <button className="ds-btn ds-btn-sm ds-btn-primary" type="button" id="open-project-go-install" onClick={onInstall}>
            {t("К установке и составу →")}
          </button>
        </div>
      ) : (
        <div className="ds-op-launch">
          <b>{t("Команда запуска для другой консоли")}</b>
          <CopyBox command={item.command} id="open-project-command" copyId="open-project-copy" primary copied={copied} onCopy={onCopy} />
          <span className="ds-op-hint">{t("Сервер консоли не переключается между репозиториями: запустите команду в терминале.")}</span>
        </div>
      )}
    </Panel>
  );
}

export function ProjectsTab({ facts, home, copied, onCopy, onInstall }: { facts: OpenProjectFacts; home: HomeSnapshot | null; copied: string; onCopy: Copy; onInstall: () => void }) {
  const { t } = useI18n();
  const [selected, setSelected] = useState<string | null>(null);
  const candidates = facts.candidates;
  const shown = candidates.find((item) => item.path === selected) ?? candidates.find((item) => item.current) ?? candidates[0] ?? null;
  return (
    <div className="ds-op-projects">
      <ProjectList candidates={candidates} shown={shown} onSelect={setSelected} copied={copied} onCopy={onCopy} />
      {shown ? (
        <ProjectDetail item={shown} facts={facts} home={home} copied={copied} onCopy={onCopy} onInstall={onInstall} />
      ) : (
        <Panel id="open-project-detail" className="ds-op-detail" title={t("Детали проекта")}>
          <p className="ds-empty">{t("Проектов для открытия не найдено")}</p>
        </Panel>
      )}
    </div>
  );
}
