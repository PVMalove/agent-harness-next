# /to-pull-requests — PR, ticket closure and integration PR

Run `/to-pull-requests <ticket>` manually (in Codex, use `$to-pull-requests`) after [`/implement`](implement.md) or
[`/fast-implement`](fast-implement.md) pushed the issue branch. The skill opens the PR/MR only after your separate
confirmation. Once you confirm the merge, it closes the ticket, unblocks dependent tickets and removes
the [worktree](../concepts/worktrees.md). The skill itself never merges.

## Resuming

The merge confirmation usually comes in another session. Step 0 finds the PR/MR of the current branch
(`gh pr list --head <branch> --state all`, on GitLab `glab mr list --source-branch <branch>`): without
a PR the skill starts at step 1, with an open PR it goes to verification and the handoff, and with a
merged one to the merge checks, the ticket closure and the cleanup.

## Child ticket PR

1. The target branch is `--target <branch>` when the flag is given; else the target of the
   ticket's [bugfix batch](../guides/fix-bug.md) that [`/fix-bug`](fix-bug.md) drove; else the ticket's `## Integration Branch` or the local
   ticket's `**Integration branch:**` line, and without them `base_branch`. If `--target` differs
   from the bugfix batch target, the skill stops. A `release/*` target is allowed only for a
   [`type::hotfix`](../reference/labels.md) ticket, and a `type::bug` ticket of a bugfix batch goes only to `integration/*`.
   The ticket also gives its one
   `type::*` label: with none or more than one, the skill stops and asks for the type instead of
   inferring it from the title or the diff.
2. The branch must be clean, match `branch_pattern`, not be a `release/*` branch and equal its
   upstream branch. When a sandbox
   keeps `.git/config` read-only, `git push -u` records no upstream; the skill then compares `HEAD`
   with the SHA from `git ls-remote origin refs/heads/<branch>`. For the same reason a GitHub PR is
   opened with an explicit `--head <branch>`, and a GitLab MR with
   `glab api projects/<project-id>/merge_requests -X POST`, because `glab mr create` writes
   `.git/config` before its API request.
3. QA first, then confirmation. Without the backend-orchestration opt-in, and for `pipeline::fast`,
   the skill runs [`/qa-gate`](qa-gate.md). In an opt-in project it validates the accepted QA evidence of the exact
   SHA and calls [`integration next`](../guides/orchestration/publish.md) per `references/integration-route.md`, part A, instead of
   rerunning QA.
4. The PR body follows the [`git-workflow.md`](../agents/git-workflow.md) §3 template and is built from the ticket and the
   verification evidence, not from the diff alone. Under Verification, each `Action -> Verify`
   criterion appears with its command and result; a criterion without evidence goes under Not
   verified & risks. The ticket's `Out of scope` and the epic's Non-Goals state what the PR
   deliberately does not change. The footer (`Closes #<ID>` or `Related to #<ID>`) is chosen by
   `.harness/instructions/git-workflow.md` §2 step 6 → Ticket footer; the skill keeps no copy of that rule.
5. The separate readiness question names the QA result and, in an opt-in project, `candidate_sha`,
   `target_sha` and `qa_source`. PR metadata follows the "Project-Only Metadata" rule of §1.
   The PR gets the `pr::ticket` label and the ticket's `type::*` label; `pr::ticket` also marks the
   PR of an epic-less ticket into `base_branch`. The labels tell a ticket PR from an integration PR
   and let you filter PRs by type.
6. A `task-report::required` report is published in the `## Completion report` format of
   [`project-memory.md`](../concepts/memory.md); otherwise `memory sync` skips it.
7. On GitHub the skill links the open PR to the ticket in the `Development` field when the tracker has not
   done it itself, for example for a PR into `integration/*` or `release/*`. On a failure the skill only
   warns and continues.
8. After the PR opens in an opt-in project, part B of `references/integration-route.md` collects CI
   through `integration collect-ci` or runs `integration local-qa`. With
   `verification_plan_policy.ticket_diff_selection` on, a ticket PR into `integration/*` is confirmed
   by the run of its own diff (`ticket-diff`, CI `verify-light`), and the `light_check` reason never
   confirms a `full` pair. The pair of a bugfix ticket into `integration/*` or `release/*` is
   confirmed by the `ticket-impact` evidence of its batch, and a pair into `base_branch` only by
   `full`.

## After the merge

The skill proves the merge from the PR/MR state (merged into the expected target, head SHA equal to the
branch SHA), not from Git history, and for an opt-in project checks the tree of the merge commit
(`--merge-commit`, `merge-tree-mismatch`). It then replaces `status::in-progress` with `status::done`, closes the ticket or verifies its auto-close with
the commands of `.harness/instructions/git-workflow.md` §2 step 7 → Close the ticket after merge, and
moves to `status::ready` the tickets that no longer have an open blocker. Drafts in `docs/tasks/` are
not tickets. The `status::done` label is set before an explicit close, or right after the verified
close when the tracker closed the ticket by `Closes #<ID>`. The ticket closes right after the merge
into `integration/*`, without waiting for the integration PR, so native `blocked_by` links clear.
In an opt-in project the skill marks the batch of an epic-less ticket merged into `base_branch` for
deletion with `batch mark-delete --after-merge --merge-commit <sha>` and names the marked and skipped
batches; a refusal does not reopen the ticket. A managed worktree is removed with `coordinator.py worktree remove`, a session worktree
with the runtime's tool. When the sandbox blocks the removal, the skill hands you the command.

The skill deletes the local branch only after a proven merge and your consent. For a PR/MR, the PR
itself proves the merge: its merged state and a head SHA equal to the branch, because after a squash or
rebase merge `git branch -d` does not see the merge. [`harness branch-delete <repo> <branch-name>`](../reference/cli.md)
deletes the branch: it refuses when the branch does not match `branch_pattern`, is checked out in a
worktree, or has a tip that is neither reachable from `origin` nor the head of a merged PR/MR. For a
local tracker without a PR, `git branch -d` deletes the branch after the `git merge-base --is-ancestor`
check. When the PR is not merged or the SHAs differ, the branch stays. The skill deletes the `origin` branch with `git push origin --delete <branch-name>`
after the same check and your consent; when a project hook blocks the command, the skill names the reason and hands
you the command.
When
the epic's last child ticket closes, the skill offers `/to-pull-requests --release <epic>`.

## Integration PR (`--release <epic>`)

Following `references/release.md`, the mode opens the integration PR of the epic's integration branch
into `base_branch` or, with `--target <branch>`, into another `integration/*` branch. It checks that
every child ticket is closed and runs the full `/qa-gate` on the head of the integration branch in its
clean checkout or in a worktree of its own. In an opt-in project the integration PR passes the same
[Release Gate](../guides/qa-gate.md) as a ticket PR: `integration prepare --ticket "#<epic>" --branch "<integration-branch>"`
records the pair of the integration branch head and the target (another `integration/*` through
`--target`), and `integration next` takes it through `confirm-pr`, a CI or local-QA check of that
pair, and `handoff`. The pair always requires the full check, and a moved head or target is a new
pair. The harness never rewrites an `integration/*` branch: when the target moves, a child ticket
fixes the branch and `integration prepare` runs again. The epic criteria are checked
against evidence on the same SHA. Every epic criterion is required: missing evidence for any criterion
blocks the PR before the confirmation request.

The PR gets the `pr::integration` label and no `type::*` label, because it collects tickets of several
types. `pr::integration` marks every PR whose head is an `integration/*` branch, including one into
another `integration/*` branch. The body lists child PRs without closing keywords and the results by
epic criterion; a child closed as `resolution::wontfix` has no PR and is listed separately. The
footer is `Closes #<epic>` only for the `base_branch` target, otherwise `Related to #<epic>`. The separate
confirmation applies to the verified SHA; you do the merge.

After a confirmed merge into `base_branch`, the skill closes the epic, replaces its `status::specs`
with `status::done` and offers [`/delivery-stats <epic>`](delivery-stats.md). When the epic has no `status::specs` or
more than one `status::*` label, the skill stops and asks you. A merge into another `integration/*`
branch leaves the epic open. The skill removes only the worktree it created and never deletes the
integration branch: it asks whether the branch is needed for the next epic and, on a no, gives you
the deletion commands. This mode never changes `CHANGELOG.md` or the project version.

A local markdown tracker has no PR: the mode checks that every ticket in `.scratch/<feature>/issues/`
reads `**Workflow:** done`, shows the criterion results in place of a PR body and asks you to merge
the integration branch into the target. After your confirmation, it checks the merge with
`git merge-base --is-ancestor` and offers `/delivery-stats`.

![PR continuation after an accepted publish](../diagrams/previews/pr-continuation.workflow.png)

[Source SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/to-pull-requests/SKILL.md)

## See also {#see-also}

- [Git workflow](../agents/git-workflow.md): the rules for branches, commits, PRs, and closing a ticket.
- [Publish and PR](../guides/orchestration/publish.md): the path from an accepted QA to the merge and the checks of the SHA pair.
- [The require-qa-gate hook](../hooks/require-qa-gate.md): why a PR does not open without passed checks.
- [The pr-composer subagent](../agents/pr-composer.md): how the PR body is filled in.
- [/delivery-stats](delivery-stats.md): what a closed epic cost.
- [Label reference](../reference/labels.md): the meaning of every label and who sets it.
