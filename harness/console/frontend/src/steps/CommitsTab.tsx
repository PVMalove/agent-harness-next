/* «Коммиты» of a session (v4 R6): the commits of the batch's issue branch over its integration base
   (`batch.commits`, a read-only `git log <base>..<head>` in the batch worktree). The head names the
   branch, the base, the counts and the publication state; a switch keeps the whole batch or only
   this session's commits, the others muted. Every commit unfolds to its files with A/M/D and +/−,
   its three delivery checks, the HEAD mark and the `git show --stat` command. The uncommitted files
   of the worktree come first. A role that did not commit says which snapshot it reads. */
import { useState } from "react";
import { useI18n } from "../i18n";
import { COMMIT_CHECK_IDS } from "../ws/batchCommits";
import type { BatchCommit, BatchCommits, CommitCheck, CommitFile } from "../ws/batchCommits";
import type { RosterDispatch } from "../ws/steps";
import { roleName } from "./ActivityViews";

const CHECK_LABELS: Readonly<Record<(typeof COMMIT_CHECK_IDS)[number], string>> = {
  tests_before_commit: "тесты до коммита",
  no_attribution: "без атрибуции",
  branch_pattern: "ветка по branch_pattern",
};
const CHECK_TONE: Readonly<Record<CommitCheck["state"], string>> = { passed: "ds-dot-ok", failed: "ds-dot-err", unknown: "" };
const CHECK_STATE: Readonly<Record<CommitCheck["state"], string>> = { passed: "пройдена", failed: "не пройдена", unknown: "не проверено" };

/** The roles that read a snapshot and report, never commit. */
const READERS: ReadonlySet<string> = new Set(["architect", "review", "code-review", "qa"]);

const short = (sha: string | null) => (sha ? sha.slice(0, 8) : "—");
const lines = (files: readonly CommitFile[], key: "added" | "deleted") => files.reduce((total, file) => total + (file[key] ?? 0), 0);
/** `type: subject` of a conventional commit as its type and its subject; another subject stays whole. */
const split = (subject: string): [string | null, string] => {
  const found = /^([a-z]+!?):\s+(.*)$/.exec(subject);
  return found ? [found[1]!, found[2]!] : [null, subject];
};
const clock = (iso: string) => /T(\d{2}:\d{2})/.exec(iso)?.[1] ?? "";

/** The commits this session made in the branch: the ones attributed to its dispatch. */
export const sessionCommits = (data: BatchCommits, session: RosterDispatch): BatchCommit[] =>
  data.commits.filter((commit) => commit.dispatch_id === session.dispatch_id);

function Delta({ files }: { files: readonly CommitFile[] }) {
  return (
    <span className="ds-aa-delta">
      <span className="ds-aa-add">+{lines(files, "added")}</span>
      <span className="ds-aa-del">−{lines(files, "deleted")}</span>
    </span>
  );
}

function FileRow({ file, className }: { file: CommitFile; className: string }) {
  return (
    <div className={className} data-status={file.status}>
      <span className={`ds-aa-gst ds-aa-gst-${file.status === "?" ? "U" : file.status}`}>{file.status}</span>
      <span className="ds-aa-path" title={file.path}>
        {file.path}
      </span>
      {file.added === null && file.deleted === null ? <span className="ds-aa-delta">—</span> : <Delta files={[file]} />}
    </div>
  );
}

export function CommitsTab({ session, data, error }: { session: RosterDispatch; data: BatchCommits | null; error: string | null }) {
  const { t } = useI18n();
  const [scope, setScope] = useState<"batch" | "mine">("batch");
  if (error && !data) {
    return (
      <p className="ds-alert ds-alert-err" role="alert" data-code={error}>
        {t("Коммиты batch не получены: {code}", { code: error })}
      </p>
    );
  }
  if (!data) return <div className="ds-aa-empty">{t("Загрузка…")}</div>;
  if (data.source === null) {
    return (
      <div className="ds-aa-empty" id="work-commits">
        {data.error ?? t("У batch ещё нет ветки: worktree создаётся при первом запуске пишущей роли.")}
      </div>
    );
  }
  const mine = sessionCommits(data, session);
  const shown = scope === "mine" ? mine : data.commits;
  const files = new Set(data.commits.flatMap((commit) => commit.files.map((file) => file.path))).size;
  const all = data.commits.flatMap((commit) => commit.files);
  const own = data.dispatches.find((entry) => entry.dispatch_id === session.dispatch_id);
  const snapshot = own?.snapshot_commit ?? null;
  const pushed = data.publication.state === "pushed";
  return (
    <div className="ds-aa-git" id="work-commits" data-scroll="list" tabIndex={0} role="region" aria-label={t("Коммиты")}>
      <div className="ds-aa-git-head">
        <span className="ds-aa-git-head-l">
          <code>⎇ {data.branch ?? "—"}</code>
          <span aria-hidden="true">←</span>
          <code>
            {data.integration_ref ?? "—"} @{short(data.base)}
          </code>
          <span className="ds-aa-pill" id="work-publication" data-state={data.publication.state}>
            <i className={`ds-dot${pushed ? " ds-dot-ok" : ""}`} />
            {pushed
              ? t("запушено · {sha}", { sha: short(data.publication.published_sha) })
              : t("локально · публикует dispatch publish после QA")}
          </span>
        </span>
        <span className="ds-aa-git-sum">
          <span>{t("{commits} комм. · {files} файлов", { commits: data.commits.length, files })}</span>
          <Delta files={all} />
          <span className="ds-aa-scope" role="group" aria-label={t("Коммиты batch или роли")}>
            <button type="button" aria-pressed={scope === "batch"} onClick={() => setScope("batch")}>
              {t("Весь batch")}
            </button>
            <button type="button" aria-pressed={scope === "mine"} onClick={() => setScope("mine")}>
              {roleName(session.role)} · {mine.length}
            </button>
          </span>
        </span>
      </div>
      {data.error ? (
        <p className="ds-alert ds-alert-warn" role="status">
          {data.error}
        </p>
      ) : null}
      {mine.length === 0 ? (
        <div className="ds-aa-banner" id="work-commits-note">
          <i className="ds-dot" />
          <span>
            {READERS.has(session.role) ? (
              <>
                {t("Роль {role} не коммитит в эту ветку: она читает snapshot", { role: roleName(session.role) })} <code>{short(snapshot)}</code>{" "}
                {t("и сдаёт отчёт. Ниже — коммиты batch.")}
              </>
            ) : (
              <>
                {t("У сессии {role} нет коммитов в этой ветке; она начала со snapshot", { role: roleName(session.role) })} <code>{short(snapshot)}</code>.
              </>
            )}
          </span>
        </div>
      ) : null}
      {data.uncommitted && data.uncommitted.length ? (
        <div className="ds-aa-dirty" id="work-uncommitted">
          <b>
            <i className="ds-dot ds-dot-warn" />
            {t("Не закоммичено в worktree · {count}", { count: data.uncommitted.length })}
          </b>
          {data.uncommitted.map((file) => (
            <FileRow key={file.path} file={file} className="ds-aa-dirty-row" />
          ))}
        </div>
      ) : null}
      {shown.length ? (
        <div className="ds-aa-git-list">
          {shown.map((commit) => {
            const [type, subject] = split(commit.subject);
            const ours = commit.dispatch_id === session.dispatch_id;
            return (
              <details
                key={commit.sha}
                className={`ds-aa-commit${ours ? " ds-aa-commit-mine" : " ds-aa-commit-other"}${commit.head ? " ds-aa-commit-head" : ""}`}
                data-sha={commit.sha}
              >
                <summary>
                  <span className="ds-aa-gnode" aria-hidden="true" />
                  <span className="ds-aa-sha">{commit.sha.slice(0, 8)}</span>
                  <span className="ds-aa-subj" title={commit.subject}>
                    {type ? <em>{type}:</em> : null} {subject}
                  </span>
                  <span className="ds-aa-grole" title={commit.role_source ?? undefined}>
                    {commit.role ? roleName(commit.role) : t("роль не записана")}
                  </span>
                  <Delta files={commit.files} />
                  <span className="ds-aa-gat">{clock(commit.authored_at)}</span>
                  <span className="ds-aa-chev" aria-hidden="true">
                    ▸
                  </span>
                </summary>
                <div className="ds-aa-gbody">
                  <div className="ds-aa-gfiles">
                    {commit.files.map((file) => (
                      <FileRow key={file.path} file={file} className="ds-aa-gfile" />
                    ))}
                    {commit.files_total > commit.files.length ? (
                      <span className="ds-aa-note">{t("Показаны {shown} из {total} файлов.", { shown: commit.files.length, total: commit.files_total })}</span>
                    ) : null}
                  </div>
                  <div className="ds-aa-checks">
                    {commit.checks.map((check) => (
                      <span
                        key={check.id}
                        className="ds-aa-check"
                        data-check={check.id}
                        data-state={check.state}
                        title={`${t(CHECK_STATE[check.state])}${check.evidence ? ` · ${check.evidence}` : ""}`}
                      >
                        <i className={`ds-dot ${CHECK_TONE[check.state]}`} />
                        {t(CHECK_LABELS[check.id])}
                      </span>
                    ))}
                    {commit.head ? (
                      <span className="ds-aa-check" data-check="head">
                        <i className="ds-dot ds-dot-ok" />
                        {t("HEAD ветки")}
                      </span>
                    ) : null}
                  </div>
                  <span className="ds-aa-cmd">
                    $ <code>git show --stat {commit.sha.slice(0, 8)}</code>
                  </span>
                </div>
              </details>
            );
          })}
        </div>
      ) : (
        <div className="ds-aa-empty">
          {scope === "mine" ? t("У роли {role} нет коммитов в этой ветке.", { role: roleName(session.role) }) : t("В ветке batch ещё нет коммитов.")}
        </div>
      )}
      {data.commits_truncated ? <span className="ds-aa-note">{t("Показаны последние 200 коммитов.")}</span> : null}
      <div className="ds-aa-foot">
        {t("Источник")}: <code>git log {short(data.base)}..{short(data.head)}</code>{" "}
        {t(data.source === "worktree" ? "в worktree batch" : data.source === "branch" ? "в локальной ветке" : "по последнему head из отчёта")},{" "}
        {t("только чтение. Агент коммитит в issue-ветку; в")} <code>{data.integration_ref ?? "integration"}</code> {t("вливает только разработчик.")}
      </div>
    </div>
  );
}
