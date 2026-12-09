/* The batch.commits reply of «Ход работы» → «Коммиты»: the commits of a batch branch over its
   integration base, read with local Git in the batch worktree (or the local branch, or the
   newest reported head once both are gone), the uncommitted files of the worktree and the
   publication state. The shape follows harness/console/kernel/batch_commits.py and backend/infrastructure/batch_git.py by
   hand. Git records no role: the role of a commit is the one whose report listed it
   (`commit_map`) or reported a head at or after it (`report_head`); null when no report did. */
import { count, exact, flag, list, nullable, string } from "./ledger";
import type { Check } from "./ledger";

export interface CommitFile {
  /** A, M, D or T for a commit; `?` marks an untracked worktree file. */
  status: string;
  path: string;
  /** Lines; null for a binary or untracked file. */
  added: number | null;
  deleted: number | null;
}

export interface BatchCommit {
  sha: string;
  subject: string;
  authored_at: string;
  /** At most 200 files; `files_total` counts them all. */
  files: CommitFile[];
  files_total: number;
  role: string | null;
  dispatch_id: string | null;
  role_source: "commit_map" | "report_head" | null;
  head: boolean;
}

export interface BatchPublication {
  /** `pushed` once a publish dispatch reported its push, else `local`. */
  state: "local" | "pushed";
  dispatch_id: string | null;
  published_sha: string | null;
  /** The local remote-tracking ref of the branch as of the last fetch; never fetched. */
  remote_tip: string | null;
}

/** A dispatch of the batch: the snapshot it reads and the commits attributed to it. */
export interface BatchDispatch {
  dispatch_id: string;
  role: string | null;
  purpose: string | null;
  state: string | null;
  snapshot_commit: string | null;
  commits: number;
}

export interface BatchCommits {
  batch_id: string;
  ticket: string | null;
  branch: string | null;
  integration_ref: string | null;
  /** The pinned integration base the log starts from. */
  base: string | null;
  worktree: string | null;
  /** Where the log was read: the registered worktree, the local branch, the newest head a
      report recorded (a merged batch whose worktree and branch are gone), or nowhere. */
  source: "worktree" | "branch" | "reported_head" | null;
  head: string | null;
  error: string | null;
  /** Newest first, at most 200. */
  commits: BatchCommit[];
  commits_truncated: boolean;
  /** null when the log was not read in a worktree. */
  uncommitted: CommitFile[] | null;
  publication: BatchPublication;
  dispatches: BatchDispatch[];
}

const oneOf =
  (values: readonly (string | null)[]): Check =>
  (value) =>
    (typeof value === "string" || value === null) && values.includes(value);
const file = exact({ status: string, path: string, added: nullable(count), deleted: nullable(count) });

const snapshot = exact({
  batch_id: string,
  ticket: nullable(string),
  branch: nullable(string),
  integration_ref: nullable(string),
  base: nullable(string),
  worktree: nullable(string),
  source: oneOf(["worktree", "branch", "reported_head", null]),
  head: nullable(string),
  error: nullable(string),
  commits: list(
    exact({
      sha: string,
      subject: string,
      authored_at: string,
      files: list(file),
      files_total: count,
      role: nullable(string),
      dispatch_id: nullable(string),
      role_source: oneOf(["commit_map", "report_head", null]),
      head: flag,
    }),
  ),
  commits_truncated: flag,
  uncommitted: nullable(list(file)),
  publication: exact({
    state: oneOf(["local", "pushed"]),
    dispatch_id: nullable(string),
    published_sha: nullable(string),
    remote_tip: nullable(string),
  }),
  dispatches: list(
    exact({
      dispatch_id: string,
      role: nullable(string),
      purpose: nullable(string),
      state: nullable(string),
      snapshot_commit: nullable(string),
      commits: count,
    }),
  ),
});

/** The facts of a batch.commits reply, or null for any other shape. */
export function parseBatchCommits(value: unknown): BatchCommits | null {
  return snapshot(value) ? (value as BatchCommits) : null;
}
