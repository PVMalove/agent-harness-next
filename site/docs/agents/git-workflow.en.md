# Git workflow: feature branch + PR

This guide defines only the rules for Git, tickets, and PRs. The opt-in [backend orchestration](../backend-orchestration.md), which [`/implement`](../skills/implement.md) drives, follows `.harness/orchestration/playbook.md`.

### 1. Fundamental Constraints & Tooling { #1-fundamental-constraints-tooling }

The rules of this section ship as the runtime rule `.claude/rules/git-delivery.md` (source `harness/project/rules/git-delivery.md`). Claude Code loads it automatically. Codex does not load `.claude/rules/`: the Runtime section of `AGENTS.md` tells it to read the file at the start of every session. For Codex this is an explicit read through a pointer, not automatic loading. In the installed `.harness/instructions/git-workflow.md`, section 1 is a pointer to this rule with the list of rule names.

* **Zero Direct Commits:** `base_branch`, every `integration/*` branch and every `release/*` branch are protected targets. Agents commit and push only from an isolated issue branch matching `branch_pattern`. A push that only creates a `release/X.Y` branch absent on the remote is allowed: the first hotfix of a released line creates it from the line's latest `vX.Y.Z` tag after the developer confirms. The Git hooks allow two exceptions for [`/publish-epic`](../skills/publish-epic.md) and a new `integration/*` branch that is absent on the remote. First, `/publish-epic` may commit the grill docs to that branch. The grill docs are `CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**`, and `**/docs/adr/**`. The commit must be a standalone `git commit` with only message options. The index must contain only grill docs. Second, `/publish-epic` may push that branch to create it. For the commit, the hook checks `origin`; for the push, it checks the remote in the command. The hook blocks the command when the branch exists there or when it cannot check the remote.
* **CLI Only:** Rely exclusively on `git` and your tracker's CLI — GitHub CLI (`gh`) or GitLab CLI (`glab`) — for repository and task operations. On GitLab, name the project explicitly in every command: each `glab` command takes `-R <project-url>`, and each `glab api` call is written `GITLAB_HOST=<host> glab api projects/<project-id>/...`. `<host>`, `<project-url>` and `<project-id>` are defined in [issue-tracker.md](issue-tracker.md) → GitLab → Conventions.
* **Body via File, Not Inline:** Every body or comment published through `gh`/`glab` MUST come from a file at a readable literal path — never an inline `--body "..."`, `--description "..."` or `--message "..."`, a shell heredoc, a shell variable, or `-` (stdin). Nested quotes, backticks, and PowerShell's escaping rules all break inline text unpredictably, and the public-metadata hook ([`block-public-attribution`](../hooks/block-public-attribution.md)) checks the file's content and rejects a shell-variable, stdin, or missing path. Both trackers follow one publication contract:
  * **GitHub:** issue, PR, and comment bodies go through `--body-file <path>` (`gh issue create`/`edit`, `gh pr create`/`edit`, `gh issue comment`, `gh pr comment`).
  * **GitLab:** MR and issue bodies go through `--description-file <path>` (`glab mr create`/`update`, `glab issue create`/`update`); an MR opened through `glab api projects/<project-id>/merge_requests -X POST` takes its description as `-F description=@<path>`. Issue and MR comments go through the notes API: `GITLAB_HOST=<host> glab api projects/<project-id>/issues/<iid>/notes -F body=@<path>` and `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests/<iid>/notes -F body=@<path>`, because `glab issue note` and `glab mr note` take only an inline `--message` and cannot read a file.

  For an issue or spec, the path is the already-written draft file (see [issue-tracker.md](issue-tracker.md)). For a PR/MR body or a comment (including a `task-report::required` completion report posted as an issue comment), use repository scratch only: `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md` for a PR/MR body, or `.harness/.sandboxes/pr_body/issue-comment-<issue>-<slug>.md`/`pr-comment-<issue>-<slug>.md` for a comment — the enforcing hook ([`block-scratch-outside-docs-tasks`](../hooks/block-scratch-outside-docs-tasks.md)) checks the basename and only allows one containing `pr-body`, `pr-comment`, or `issue-comment`; any other name in that same directory is rejected. Run one publication command per shell call. Never `docs/tasks/`; delete the file only after the command succeeds, and retain it on failure for retry.
* **Project-Only Metadata:** Commit messages, PR/MR titles and bodies, issue text, and comments describe the project change. Runtime, assistant and model names (Claude, Codex, OpenAI, ChatGPT, GPT, Copilot, Gemini) and project paths are allowed. When forming a commit, never add the agent itself as an author or coauthor. Human developer `Co-Authored-By` trailers are allowed. Do not add automatic attribution such as "generated/written by <assistant>", an AI-generated mark, or an assistant session URL. The local hook (`block-public-attribution`) rejects known assistant signatures and these attribution forms; it does not establish a person's identity. The harness installs no CI check in a target project, so a project that wants a server-side check adds its own.
* **Issue First:** No development begins without a registered ticket. All implementation tasks MUST be created beforehand using `gh issue create` (`glab issue create -R <project-url>` on GitLab). For the local markdown tracker, creating the ticket file under `.scratch/<feature-slug>/issues/` satisfies this instead — see [issue-tracker.md](issue-tracker.md). `/implement` runs the gated architect → developer → code-review → qa → publish pipeline and ends after the accepted candidate is published, then offers the separate manual `/to-pull-requests <ticket>` command for PR and ticket wrap-up; [`/fast-implement`](../skills/fast-implement.md) ends the same way after its own commit and push.
* **Zero Auto-Merge:** The agent must never merge a pull request itself (`gh pr merge`/`glab mr merge` or equivalent). Merging into `integration/*` or `base_branch` is exclusively a manual action performed by the developer, after they confirm in the Human QA & Merge step below. This is unconditional regardless of the ticket's `hitl`/`afk` execution mode (see [triage-labels.md](triage-labels.md)) — `afk` means an agent can implement the work unattended, never that it may ship unattended.
* **PR Confirmation Required:** The agent must not run `gh pr create`/`glab mr create`, or the `glab api` POST to `merge_requests` that opens an MR, without first getting the developer's explicit go-ahead that the branch is ready to become a PR. This is a separate, earlier checkpoint than Human QA & Merge below (which covers review *after* the PR already exists) — finishing implementation, tests, and code-review does NOT by itself imply consent to open the PR. Like Zero Auto-Merge above, this gate does not relax for `afk`-labeled tickets.

### 2. Workflow Sequence { #2-workflow-sequence }

An epic selects one integration branch named `integration/<service-or-team>`. [`/to-spec`](../skills/to-spec.md) writes the
specification locally. `/publish-epic` publishes the epic, records the branch under
`## Integration Branch`, and creates it from `origin/<base_branch>` when it is absent. [`/to-tickets`](../skills/to-tickets.md) copies the exact value to every child ticket. The
integration branch is the PR target for child work. A separate integration PR takes the integration branch into `base_branch` or another `integration/*` branch (step 8).

The [release model](../guides/release.md) has three more parts. Ticket PRs add changelog fragments, and only a release changes `CHANGELOG.md` and the version files (step 9). A released line `X.Y` gets a protected `release/X.Y` branch on demand, and hotfixes go into it (step 1). Released changes return through Sync-PRs (step 10).

1. **Initialization (Branching):**
   An isolated issue branch is created for each task from the epic's exact integration branch — never from whatever branch happens to already be checked out. If the task has no epic, use `base_branch`.
   * **Hotfix:** a `type::hotfix` ticket branches from `release/X.Y` of the latest released line (the highest `vX.Y.Z` tag) and targets it; an explicit choice of line allows an older one. When `release/X.Y` is absent, it is created from the line's latest `vX.Y.Z` tag only after the developer confirms, with `git branch release/X.Y vX.Y.Z` and a push that only creates it. A fix already merged into `base_branch` after the line's tag reaches `release/X.Y` through a separate hotfix ticket that cherry-picks the commit.
   * **Bug without an epic:** a `type::bug` ticket targets an `integration/*` branch. If it has no epic, it becomes a child ticket of the epic of its target integration branch after the developer confirms: the epic becomes its parent and the ticket gets the epic's `## Integration Branch` section. The integration PR then counts it as an ordinary child ticket.
   * **Format:** must match `branch_pattern` in [`.harness/project.json`](../getting-started/settings/project.md) (default: `feature/issue-<ID>-<short-slug>`, where `<ID>` is the tracker issue number and `<short-slug>` is a short task description — transliterated, words separated by hyphens or underscores).
   * **Command:** `git fetch origin <integration-branch> && git switch -c feature/issue-<ID>-<slug> --track origin/<integration-branch>`. For an epic-less task, replace `<integration-branch>` with the required `base_branch` from `.harness/project.json`. A coordinator creates the issue [worktree](worktrees.md) with `coordinator.py worktree create` instead (see `.harness/skills/implement/references/issue-worktree.md`, installed with `engineering-suite`; [translation](../skills/implement.md#issue-worktree)); `git push -u` in step 2 then sets the upstream.
   * **GitHub linked branch:** on a GitHub tracker, create the branch on the remote as a linked branch of the ticket before the command above: `gh issue develop <ID> --name feature/issue-<ID>-<slug> --base <integration-branch>`. `gh issue develop` records the branch under the ticket's `linkedBranches`; for a non-default target (`integration/*`, `release/*`), GitHub leaves `closingIssuesReferences` and the PR's Development section empty unless step 6 links the PR explicitly via `addCloseIssueReferences` (a closing keyword links a PR only when it targets the default branch). Then fetch the branch and switch to it: `git fetch origin feature/issue-<ID>-<slug> && git switch -c feature/issue-<ID>-<slug> --track origin/feature/issue-<ID>-<slug>`; a coordinator passes `--base origin/feature/issue-<ID>-<slug>` to `worktree create`. If `gh issue develop` refuses because the branch already exists, keep that branch and tell the developer that the ticket is not linked to it. On GitLab, the ticket reference in the MR description links the MR to the issue, so the plain command applies.
2. **Post-branch Push:**
   * Immediately after creating the branch, push it to the remote (`origin`) so it exists there: `git push -u origin feature/issue-<ID>-<slug>`.
   * A sandbox can keep `.git/config` read-only. `git push -u` then pushes the branch but fails to record the upstream (`could not lock config file`). This is normal: compare the pushed SHA with `git ls-remote origin refs/heads/feature/issue-<ID>-<slug>` instead of the upstream branch.
3. **Implementation & Quality Assurance (TDD):**
   * Write code test-first (TDD) and run the local tests before every commit.
   * **Changelog fragment:** a ticket that changes behavior for the user adds `changelog.d/<issue>.md` in the same diff: front-matter `bump` (`patch`, `minor` or `major`) and `category` (a Keep a Changelog section), then one changelog entry ending with `(#<issue>)`. A ticket that changes only documentation needs none. A ticket PR never edits `CHANGELOG.md` and never changes the version in a version file.
4. **Committing Changes:**
   * Commits are made only to the current issue branch. Before the first edit and before every commit, verify that the current branch matches `branch_pattern` and is not `base_branch`, `integration/*` or `release/*`.
   * Commit messages follow the **Semantic Commit Messages** standard (e.g., `feat: ...`, `fix: ...`, `refactor: ...`).
5. **Continuous Push:**
   * Push commits to the remote (`origin`) both while implementing the task and after addressing code-review feedback: `git push origin feature/issue-<ID>-<slug>`. Never leave finished commits sitting only in the local repo.
6. **Integration (Pull Request):** *(local markdown tracker: skip this step and step 7 — see "Issue First" above; [`/to-pull-requests`](../skills/to-pull-requests.md) sets the ticket's `**Workflow:**` to `done` after the developer confirms the merge.)*
   * First run the [`qa-gate`](../skills/qa-gate.md) skill (see [issue-tracker.md](issue-tracker.md)'s "When a skill says…" conventions for how tickets are referenced) and only proceed once it passes. A project with the backend-orchestration opt-in validates the accepted QA evidence of the exact SHA instead, as `/to-pull-requests` step 3 describes.
   * **Confirm before opening:** then, before creating the PR, explicitly ask the developer whether the branch is ready to be opened as a pull request, and state the QA result in that question. Do not run `gh pr create`, or the `glab api` POST to `merge_requests` that opens an MR, just because implementation, tests, and code-review are done — wait for an explicit go-ahead. Silence, or the mere fact that the task is otherwise complete, does not count as consent.
   * If the PR body template in [§3](#3-pr-body-template) has more structure than a short summary, follow it directly. A developer may instead configure and run [`pr-composer`](pr-composer.md) manually in the coding application; give it `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md`, pass that path to `--body-file` (`--description-file` on GitLab) below, and delete it only after the PR/MR is created successfully.
   * PR/MR creation is performed via CLI from the issue branch checkout, with an explicit target branch — without one, both CLIs target the default branch. `<target-branch>` is the epic's integration branch, `release/X.Y` for a hotfix, or `base_branch` for an epic-less ticket. `pr::ticket` labels every ticket PR, whether it targets `integration/*` or, for an epic-less ticket, `base_branch`. `<type-label>` is the ticket's one `type::*` label ([triage-labels.md](triage-labels.md)). If the ticket has no `type::*` label or more than one, the agent stops and asks the developer which type to use. The agent must not infer the type from the title or the diff:
     * **GitHub:** `gh pr create --base <target-branch> --head <issue-branch> --title '<title>' --label pr::ticket --label <type-label> --body-file <path>`.
     * **GitLab:** `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<issue-branch> -f target_branch=<target-branch> -f title='<title>' -f labels='pr::ticket,<type-label>' -F description=@<path>` (`<host>` and `<project-id>` as in [issue-tracker.md](issue-tracker.md) → GitLab → Conventions). `glab mr create` writes `.git/config` before the API request, so it fails when a sandbox keeps that file read-only.

     Keep `<title>` in single quotes and write each apostrophe in it as `'\''` in a POSIX shell or as `''` in PowerShell. The body comes from a file — see §1 ("Body via File, Not Inline"); never inline `--body` or `--description`. GitLab prints the MR URL `.../-/merge_requests/<iid>`: refer to that MR as `!<iid>` and to an issue as `#<iid>`, because GitLab numbers them separately. On GitHub both are `#<n>`.
   * **GitHub Development link:** after `gh pr create` succeeds, run separate CLI calls to inspect the PR and link it to the ticket in the PR's Development section when needed: `gh pr view <n> --json id,closingIssuesReferences`. If `<ID>` is already in `closingIssuesReferences`, skip the mutation. Otherwise read the ticket node ID (`gh issue view <ID> --json id --jq .id`) and call `gh api graphql -f query='mutation($issueId: ID!, $prId: ID!) { addCloseIssueReferences(input: {issueId: $issueId, pullRequestIds: [$prId]}) { issue { number } } }' -f issueId="<issue-id>" -f prId="<pr-id>"`. Non-default targets (`integration/*`, `release/*`) need this call because GitHub ignores closing keywords there and `gh issue develop` populates only `linkedBranches`. If reading either ID or calling `addCloseIssueReferences` fails, keep the opened PR (do not retain the deleted body file), print a clear warning that the ticket link in Development was not added, and continue.
   * **Ticket footer:** A child PR targets the epic's integration branch. Before writing its body, resolve the repository's default branch through the tracker CLI — GitHub: `gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`; GitLab: the `default_branch` field of `GITLAB_HOST=<host> glab api projects/<project-id>`. Use `Closes #<ID>` only when the PR/MR target is that default branch; otherwise use `Related to #<ID>`. GitHub ignores closing keywords on every other target branch. GitLab closes an issue by a closing pattern (the default pattern accepts `Closes #<ID>`) only when the MR or commit lands in the project's default branch: an MR into `integration/*` or any other branch closes nothing, and `Related to #<ID>` is not a closing pattern. A project can turn this auto-close off with its "Auto-close referenced issues on default branch" setting, and only an administrator of a self-managed instance changes the pattern itself, so the ticket state is always checked after a default-branch merge (step 7). The integration PR of step 8 is a separate action and does not replace child PRs.
   * **Mandatory Requirement:** The pull request body MUST follow the template in [§3 PR Body Template](#3-pr-body-template) below.
7. **Human QA & Merge:**
   * Once the PR/MR is open, return its link (on GitLab, also as `!<iid>`) and explicitly ask the developer whether they want to review the change themselves before it's considered ready — do not assume silence means approval.
   * **If the developer confirms:** tell them the PR is ready and stop there. Do not merge it — merging is always a manual action the developer performs themselves.
   * **If the developer requests changes or clarifications:** address them with new commits on the same branch (repeat steps 3–5: implement, commit, push), then ask again. Repeat until the developer confirms.
   * **Close the ticket after merge:** the only trigger is the developer's confirmation that the PR/MR was merged. The developer performs these steps when working alone; an agent may do them only after the developer confirms the merge in the active session. First prove the merge from the PR/MR state, not from Git history: a squash or rebase merge leaves the branch commits outside the target history. GitHub: `gh pr view <n> --json state,baseRefName,headRefOid` (`state` is `MERGED`, `baseRefName` is the expected target, `headRefOid` equals `git rev-parse <branch-name>`); GitLab: `glab mr view <iid> -R <project-url> -F json` (`state` is `merged`, `target_branch` is the expected target, `sha` equals `git rev-parse <branch-name>`). If it is not merged into that target or the SHAs differ, leave the ticket open with its label unchanged and tell the developer. Then replace `status::in-progress` with `status::done` ([issue-tracker.md](issue-tracker.md) → Replace the status label; on GitLab the previous label is removed explicitly with `--unlabel`) and check that the ticket carries exactly one `status::*` label. The label is set before an explicit close; when `Closes #<ID>` lets the tracker close the ticket at the merge, set it right after verifying the close. Then:
     * **`Related to #<ID>`:** close the ticket explicitly — GitHub: `gh issue close <ID> --reason completed`; GitLab: `glab issue close <ID> -R <project-url>`. `glab issue close` takes no comment, so post any closing comment first through the notes API (§1).
     * **`Closes #<ID>`:** verify that the tracker closed the ticket — GitHub: `gh issue view <ID> --json state` (`state` is `CLOSED`); GitLab: `glab issue view <ID> -R <project-url> -F json` (`state` is `closed`). GitLab closes it asynchronously after the merge, so if it still reads `opened`, read it once more; if it is still open, close it with the explicit command above and tell the developer why the tracker did not.

     Close the ticket right after a confirmed merge into `integration/*` too, so native `blocked_by` links clear; do not keep it open until the integration PR. Do not close an issue when its PR/MR merely opens or closes without merging.
8. **Integration PR (integration/* → base_branch or another integration/*):** after every child ticket of the epic is merged and closed, the developer asks for the integration PR. Run `/to-pull-requests --release <epic>`, optionally with `--target <branch>`: the target is `base_branch` by default or another `integration/*` branch. The mode checks that every child ticket is closed, runs the full `qa-gate` on the head of the integration branch in its own clean checkout or worktree, and, in a project with the `backend-orchestration` opt-in, also asks the Release Gate (`integration next`) for the pair `{candidate_sha, target_sha}`. It checks the epic criteria against evidence on that SHA, writes the §3 body with one line per child PR and no closing keyword before a child, and opens the PR/MR with the `pr::integration` label and no `type::*` label after the same separate confirmation. The footer is `Closes #<epic>` only for the `base_branch` target, otherwise `Related to #<epic>`. The mode never commits to the integration branch; a failed check becomes a new child ticket. After the developer confirms a merge into `base_branch`, the epic is closed (`Closes #<epic>` on the default branch is verified, otherwise the epic is closed explicitly), its `status::specs` is replaced with `status::done`, and `/delivery-stats <epic>` is offered; a merge into another `integration/*` branch leaves the epic open. In both cases the mode removes only the worktree it created and never deletes the integration branch: it asks the developer whether the branch is needed for the next epic. Merging stays manual, as in step 7. The integration PR never edits `CHANGELOG.md` or the version: the epic's fragments reach `base_branch` as they are.
9. **Release (`/release [--line X.Y]`):** the developer decides when to release; one version may collect several tickets. [`/release`](../skills/release.md) releases `base_branch`, or `release/X.Y` with `--line X.Y`. It computes the version (the branch's current version raised by the highest bump of its fragments) and shows it with every fragment; without fragments it stops. After the first confirmation it creates the ticket `Release vX.Y.Z` (`type::chore`) and its issue branch from the released branch, assembles the fragments into the section `## [X.Y.Z] - <date>`, deletes them and bumps every version file. It opens the release PR into the released branch only after a second, separate confirmation. A release PR is merged only after a full run on its final SHA: the full `qa-gate` and full CI; `ticket-impact` evidence never confirms a release. After the developer merges it, the publication workflow tags the merged commit `vX.Y.Z` and publishes the release; a release of an older line is not marked Latest.
10. **Sync-PR (`pr::sync`):** after a release of `release/X.Y` is merged and tagged, `/release` offers a Sync-PR from `release/X.Y` into `base_branch`, and after its merge a Sync-PR from `base_branch` into each open `integration/*` branch, never from the release branch directly into an `integration/*` branch. Each Sync-PR is opened only after its own confirmation, carries `pr::sync` and no `type::*` label, has no closing keyword and closes no ticket. Conflicts go through the existing conflict-resolution route. Merging stays manual. The next release of `base_branch` counts its version from the version files the Sync-PR brought, not from its latest tag.

### 3. PR Body Template { #3-pr-body-template }

Every PR body (or MR body) MUST start with the following HTML comment verbatim. The comment is the same for every project language. The tracker does not render it; it is a checklist for the author and a navigator for the reviewer. After the comment, write the seven sections for the actual change; the comment items map to the section headings in order. Pass the body through `--body-file` (`--description-file` on GitLab) as §1 requires.

```html
<!--
This commented block in the Pull Request body serves as a checklist for the author and a navigator for the reviewer. Each item should give a clear picture of the change's context.

1. Summary
A short summary of the end goal this pull request achieves. Reading only this point, the reviewer should understand the gist of the PR without diving into the code.

2. Affected parts of the project
The modules, architectural layers, services, or databases that were changed.

3. Business logic
Which business rules were added, changed, or removed. How the system should now behave from a business perspective.

4. What changed
A technical description of the implementation — patterns used, classes/interfaces added, signature changes.

5. Verification
How the functionality was tested (unit, integration, e2e, manual) — use the `qa-gate` result or the accepted QA evidence named by `/to-pull-requests`, with each `Action -> Verify` criterion of the ticket and its result.

6. Not verified & risks
Edge cases not covered by tests, potential performance issues, remaining workarounds.

7. Integration
What needs to happen when deploying to other environments — DB migrations, new env vars, dependencies on other PRs.
-->
```

Read `language` from `.harness/project.json` (default `ru`) to pick the section headings. The headings are output text in the project language: copy the headings of that language block verbatim.

When `.harness/project.json` has a `pr_checklist`, address each relevant item in the matching
body section with project evidence. Use section 7 for rollout and deployment items. Mark a relevant
item without evidence in section 6. Keep the required header, sections, and ticket footer.

**`language: ru`**:

```markdown
## Итог

## Затронутые части проекта

## Бизнес-логика

## Что изменено

## Проверка

## Не проверено и риски

## Интеграция

<!-- Выбрать ровно один footer: `Closes #<ID>` для PR в default branch; `Related to #<ID>` для любого другого target. -->
Related to #<ID>
```

**`language: en`**:

```markdown
## Summary

## Affected parts of the project

## Business logic

## What changed

## Verification

## Not verified & risks

## Integration

<!-- Choose exactly one footer: `Closes #<ID>` for a PR targeting the default branch; `Related to #<ID>` for every other target. -->
Related to #<ID>
```

## See also {#see-also}

- [Issue tracker](issue-tracker.md): the GitHub, GitLab and local tracker commands.
- [Triage labels](triage-labels.md): what the labels mean and how the states change.
- [/to-pull-requests](../skills/to-pull-requests.md): checking the branch, opening the PR and closing the ticket.
- [block-direct-master](../hooks/block-direct-master.md): which commits and pushes to protected branches are blocked.
- [check-branch-name](../hooks/check-branch-name.md): how the issue branch name is checked.
- [Releasing a version](../guides/release.md): how to set up changelog fragments and release a version of your own project.
