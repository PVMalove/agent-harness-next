# Release — Release cut

## 1. Name and localization

- **English name:** `release`
- **Russian translation:**

```text
Выпуск релиза
```

## 2. Full translation of the skill text

<div class="ah-skill-text" markdown="1">

```yaml
name: release
description: Cuts a release of `base_branch` or, with `--line X.Y`, of `release/X.Y` from changelog fragments: shows the version, then opens the release ticket, branch and PR after separate confirmations and offers the Sync-PR chain. Use explicitly when the developer decides to release; not for an epic's integration PR (use /to-pull-requests) and never to merge.
disable-model-invocation: true
```

### Release

Invoke only on an explicit request (`/release [--line X.Y]`, or `$release` in Codex). Read
[`.harness/instructions/git-workflow.md`](../agents/git-workflow.md) §1–§2, [`.harness/instructions/triage-labels.md`](../agents/triage-labels.md) and
[`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) first; if one is missing, tell the user to run
[`harness update`](../reference/cli.md) and stop. The release model is: ticket PRs add changelog fragments, and only a
release changes `CHANGELOG.md` and the version files.

`release_cut.py` below stands for `python .harness/skills/release/scripts/release_cut.py`. It prints JSON on
success; on a release error it exits 1 with one line on stderr. On GitLab, address the project as
`.harness/instructions/issue-tracker.md` → GitLab → Conventions defines.

Never merge any PR, never push to the released branch, `base_branch`, `integration/*` or
`release/*`, and never create or move a tag yourself: the publication workflow tags the merged
release commit.

#### 1. Resolve the released branch

- Without `--line`, the released branch is `base_branch` from [`.harness/project.json`](../getting-started/settings/project.md).
- With `--line X.Y`, it is `release/X.Y`. Run `git ls-remote --exit-code origin refs/heads/release/X.Y`;
  if the branch is absent, stop: a release line is created by the first hotfix of that line, not here.
- Require a clean [worktree](../concepts/worktrees.md) (`git status --porcelain` prints nothing). Fetch the released branch and
  record its SHA: `git rev-parse origin/<released-branch>`.
- Run `git switch --detach <recorded SHA>` so the plan reads the released branch's own files.

#### 2. Show the plan

Run `release_cut.py plan --repo .`. It writes nothing. On an error, stop and show the message as is: no
fragments means nothing to release; several version files found by autodetection, or version files
with diverging values, are listed by name. Never pick a version file by priority and never guess a
version: the developer sets `release.version_files` in `.harness/project.json` through an ordinary
ticket.

Show the developer the released branch with its recorded SHA, the current version, the computed
version `X.Y.Z`, the version files, the changelog file, and every fragment with its issue, bump,
category and text. Ask for the first confirmation of exactly this plan. Stop for the answer: this
step comes before any tracker or Git write. On a no, run `git switch -` and stop.

#### 3. Create the release ticket and branch

Only after the first confirmation:

1. Write the ticket body to `docs/tasks/release-vX.Y.Z/release-vX.Y.Z.md`: the released branch,
   the version, and the fragment list from the plan. Create the ticket titled `Release vX.Y.Z` in
   the project's `language` (`ru`: `Выпуск vX.Y.Z`) with the labels [`type::chore`](../reference/labels.md), `hitl` and
   `status::in-progress`:
   - GitHub: `gh issue create --title '<title>' --body-file <path>`, then
     `gh issue edit <ID> --add-label 'type::chore,hitl,status::in-progress'`.
   - GitLab: `glab issue create -R <project-url> --title '<title>' --description-file <path> --yes`,
     then `glab issue update <ID> -R <project-url> --label 'type::chore,hitl,status::in-progress'`.
   - Local tracker: a ticket file under `.scratch/release-vX.Y.Z/issues/` by
     `.harness/instructions/issue-tracker.md`.

   Rename the folder to `docs/tasks/issue-<ID>-release-vX-Y-Z/`.
2. Fetch again. If `origin/<released-branch>` moved from the recorded SHA, the plan is void: switch
   back and start again at step 1.
3. Create the issue branch from the recorded SHA of the released branch:
   `git switch -c <branch>`, where `<branch>` matches `branch_pattern` (for example
   `feature/issue-<ID>-release-vX-Y-Z`).

#### 4. Assemble the release

1. Run `release_cut.py apply --repo . --version X.Y.Z`. It recomputes the version and refuses a different
   one: then the fragments changed after the confirmation, so stop and start again at step 2 on a
   fresh branch. On success it has written the section `## [X.Y.Z] - <date>` into the changelog,
   deleted the collected fragments, and written `X.Y.Z` into every version file. If a
   `uv.lock` lies next to an updated `pyproject.toml`, `apply` also updates the local package version in
   it and adds the file to `changed`, so `uv sync --locked` passes without a manual `uv lock`.
2. If the project ships a release check (this repository: `python scripts/build_release.py --tag
   vX.Y.Z --check`), run it and stop on failure.
3. Stage only the paths the `apply` answer lists in `changed` and `removed`
   (`git add -- <path>...`), then commit as a standalone command, `git commit -m 'chore: <release
   summary>'`, by the commit rules of `.harness/instructions/git-workflow.md`.
4. Run the full [`/qa-gate`](qa-gate.md) on this commit and stop on failure. Push with `git push -u origin <branch>`.

#### 5. Confirm and open the release PR

Prepare the body by `.harness/instructions/git-workflow.md` §3 at
`.harness/.sandboxes/pr_body/pr-body-<ID>-release-vX-Y-Z.md`: the version, the assembled section,
the `/qa-gate` result and the final SHA. The footer is `Closes #<ID>` when the released branch is the
default branch, otherwise `Related to #<ID>`.

Ask the developer for a second, separate confirmation that the branch becomes the release PR; this
question is never merged with the first. Name the target branch, the version and the final SHA.
Stop for the answer. After a yes, open the PR into the released branch with the labels `pr::ticket`
and `type::chore`, one publication command per shell call. The PR title is exactly the ticket title
from step 3 (`Release vX.Y.Z`; for `ru`: `Выпуск vX.Y.Z`), with no prefix, type or other text: the
CI changelog check recognizes a release PR only by this title, and treats a PR with any other title
as a ticket PR that must not edit the changelog or the version files.

- GitHub: `gh pr create --base <released-branch> --head <branch> --title '<ticket-title>' --label pr::ticket --label type::chore --body-file <path>`.
- GitLab: `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<branch> -f target_branch=<released-branch> -f title='<ticket-title>' -f labels='pr::ticket,type::chore' -F description=@<path>`.

Delete the body file only after the command succeeds.

#### 6. Require the full run before merge

A release PR without a full run on its final SHA must not be merged. Before asking the developer to
merge, require all of these on the PR's current head SHA, the final SHA:

- a passing `/qa-gate` run on that SHA;
- full CI green on that SHA, never a light diff run;
- for a project with the [`backend-orchestration`](../backend-orchestration.md) opt-in, a pair confirmed by the `full` selection;
  `ticket-impact` or `ticket-diff` evidence never confirms a release.

If the head SHA changes, the earlier evidence is void: repeat the run. Report the evidence and ask
the developer to merge the PR themselves. Never merge it. After the developer confirms the merge,
check it from the PR state (merged into the released branch, head SHA equal to the final SHA), then
mark the ticket done and close or verify it by `.harness/instructions/git-workflow.md` §2 step 7.

#### 7. Offer the Sync-PR chain

Wait until the publication workflow has published the release, so the `vX.Y.Z` tag exists:
`git ls-remote --exit-code --tags origin refs/tags/vX.Y.Z`. A release of `base_branch` ends here.

A release of `release/X.Y` brings its changes back through a chain of Sync-PRs, never directly into
an `integration/*` branch:

1. Offer a Sync-PR from `release/X.Y` into `base_branch`.
2. Only after its merge, offer a Sync-PR from `base_branch` into each open `integration/*` branch
   (`git ls-remote --heads origin 'refs/heads/integration/*'`).

Every Sync-PR needs its own separate confirmation before it is opened. It carries the label
`pr::sync`, carries no `type::*` label, and its body has no closing keyword (`Closes`, `Fixes`,
`Resolves`); it closes no ticket. Title it `Sync <source> into <target>` and write its body to
`.harness/.sandboxes/pr_body/pr-body-<ID>-sync-<target-slug>.md`. Open it with the source branch
as head:

- GitHub: `gh pr create --base <target> --head <source> --title '<title>' --label pr::sync --body-file <path>`.
- GitLab: `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<source> -f target_branch=<target> -f title='<title>' -f labels=pr::sync -F description=@<path>`.

A conflict is resolved by the existing conflict-resolution route, never by a push to the target.
Never merge a Sync-PR.

</div>

## 3. Contracts

- **Input (Input/Brief):** `.harness/project.json` with `base_branch`, `branch_pattern` and the optional `release` object; changelog fragments in `changelog.d/`; `--line X.Y` for a release line.
- **Output (Output/Report):** the release ticket, its issue branch with the assembled `CHANGELOG.md` section and bumped version files, the release PR after a second confirmation, then the offered Sync-PRs.

## Source

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/release/SKILL.md)

## See also {#see-also}

- [Releasing a version](../guides/release.md): how to run a release step by step and what to check.
- [Release rules](../agents/releases.md): version lines, tags, and the sync order.
- [/fix-bug](fix-bug.md): fixing a bug or a hotfix through a bugfix batch.
- [/qa-gate](qa-gate.md): the full local run of checks before a PR.
- [/to-pull-requests](to-pull-requests.md): opening a PR and closing the ticket after the merge.
