# Hooks

Hooks are deterministic checks that physically block an action instead of leaving a
recommendation. A rule written only in an instruction can be missed; a rule written as a
hook returns a refusal before the command runs.

The profile is set only in the project configuration, in the `hook_policy` key. Environment variables and
tool parameters do not affect the profile choice.

## Profiles

| Behavior | `minimal` | `standard` | `strict` |
| --- | --- | --- | --- |
| Critical guards | yes | yes | yes |
| Bounded check run | warning | blocks | blocks |
| Impact-change notice on the first touch of a risky path | no | warning | warning |
| Reminder about unreported targeted checks | no | yes | yes |
| Check of a file right after an edit | no | warning | warning |
| Recheck of sensitive paths on every touch | no | no | yes |
| Refusal at high-risk boundaries | no | no | yes |

Without the `hook_policy` key, `standard` applies: the blocking set matches the familiar behavior,
so an existing project does not change mode without an explicit decision. Escalations only raise the profile
for the specified paths or roles — the validator rejects an escalation weaker than the base profile.

## Critical guards

These checks block in every profile, including `minimal`:

- **Protected branches.** A direct commit or push to the release branch and to `integration/*` is forbidden: work
  goes into an issue branch, and a human updates the protected branches through a merge.
- **Pull request merge.** The merge command is blocked unconditionally: a human always performs the merge.
- **Public attribution.** Traces of an automated executor are forbidden in commit messages and in
  PR/MR titles and bodies; in tracker text, only attribution is blocked.
- **Policy protection.** Writes to the hooks settings and directories of any AI and to the Git hooks, and changes to
  the `hook_policy` key by the agent, are blocked.
- **Files and secrets.** The agent does not change files outside the project, does not delete the project itself, does
  not show the values of keys to the model, does not add them to a commit, and does not send them to the network.
- **Commands that cannot be undone.** The hook stops changes of the system, code from the network, publication, changes
  of infrastructure, deletion of data, and a start of an AI without limits.

A person can [lift once](../concepts/hooks.md#when-you-need-the-stopped-action) the last two prohibitions and some of the
others. Nobody can allow a transfer of a secret to the network: a published key can only be revoked.

## Hooks table

| Hook | Event | What it blocks |
| --- | --- | --- |
| `protect-hook-policy` | `PreToolUse(Bash, Write, Edit, MultiEdit, NotebookEdit)`, `PostToolUse(Bash)` | Edits to the settings and hooks of every AI, the Git hooks, and `.mcp.json`, changes to the `hook_policy` and `quality_metrics.mutation` keys and to the `.harness/mutation-waivers.json` file, an answer to a request instead of a person |
| `block-direct-master` | `PreToolUse(Bash)`; the Git hooks `pre-commit`, `pre-merge-commit`, `pre-push`, `reference-transaction` (`git_hook.py`) | A commit and push to a protected branch; allows only the creation of a new integration or release branch. The Git hooks ask a person in the terminal |
| `block-pr-merge` | `PreToolUse(Bash)` | A command that merges a PR/MR, also through the API |
| `block-public-attribution` | `PreToolUse(Bash)` | Forbidden information in commit messages, in PR/MR titles and bodies, and in files passed as the body |
| `check-branch-name` | `PreToolUse(Bash)` | Creation of a branch whose name does not match `branch_pattern` |
| `check-worktree-branch-name` | `PreToolUse(EnterWorktree)` | The same name rule for the worktree tool |
| `block-scratch-outside-docs-tasks` | `PreToolUse(Write, Edit)` | Temporary artifacts outside the allowed directories; the PR title and comments — only through a file in an allowed location |
| `require-qa-gate` | `PreToolUse(Bash)` | PR/MR creation if QA did not run or failed for the current tree |
| `require-bounded-check` | `PreToolUse(Bash)` | A full run of the check suite without a summary wrapper; a targeted test is not blocked |
| `block-dangerous-git` | `PreToolUse(Bash)` | Destructive operations: `reset --hard`, `clean -f`, `branch -D`, `checkout .`, `restore .`, `push --force`, `stash drop`, `stash clear`, `worktree remove --force`, `reflog expire`, `commit --no-verify`, `push --no-verify`, and others (`git_rules.py`) |
| `protect-files` | `PreToolUse(Bash, Write, Edit, MultiEdit, NotebookEdit)`, MCP | A write, a deletion, or a change of permissions outside the project and on a server, a deletion of the checkout, `.git`, or a worktree of another task |
| `protect-secrets` | `PreToolUse(Bash, Write, Edit, MultiEdit, NotebookEdit, Read, Grep, WebFetch, WebSearch)`, MCP; the Git hook `pre-commit` | A secret shown to the model, its copy under another name, its loss, its transfer to the network or a public text, and a commit with it |
| `block-dangerous-commands` | `PreToolUse(Bash)`, MCP | Changes of the system (`sudo`, `crontab`), code from the network (`curl … \| sh`), publication, changes of infrastructure, deletion of data in a database, a start of an AI without limits |
| `impact-first-touch` | `PreToolUse(Write, Edit, MultiEdit, NotebookEdit)` | Nothing: warns about the first touch of a path whose impact is not computed from the graph |
| `sensitive-path-recheck` | `PreToolUse(Write, Edit, MultiEdit, NotebookEdit)` | Nothing: in `strict`, reports every edit of a sensitive path and writes an evidence record |
| `targeted-check-reminder` | `PreToolUse(Write, Edit, MultiEdit, NotebookEdit)`, `Stop`, `SubagentStop` | Nothing: in `standard` and `strict`, reminds to report targeted checks if files changed after the report |
| `check-edited-file` | `PostToolUse(Bash, Write, Edit, MultiEdit, NotebookEdit)` | Nothing: in `standard` and `strict`, tells the model that a changed file does not parse |
| `check-prompt-secrets` | `UserPromptSubmit` | Nothing: warns about a key or a password in the prompt of a person |
| `session-context` | `SessionStart`, `SubagentStart`, `PreCompact` | Nothing: tells the model the branch, the issue, the bans, and the open errors, and tells a person which part of the protection does not work |
| `runtime-autostart` | `PreToolUse(Bash)`, `Stop`, `SubagentStop` (Claude Code only) | Nothing: before a coordinator command, starts or reuses `harness-runtime serve`; at the end of a turn, releases the owner; a failure is a warning with the cause and the journal |
| `session-start` | `SessionStart` (Claude Code only) | Nothing: puts the [wrappers of `git`, `gh`, and `glab`](../hooks/call-guard.md) first in the `PATH` of the session |
| `count-skill-usage` | `PreToolUse(Skill)` | Nothing: counts how often skills are called |
| `mark-qa-gate-passed` | `PostToolUse(Bash)` | Nothing: records a QA pass marker for direct command runs |

The event names come from Claude Code, but the rules are the same for every AI. `PreToolUse(Bash)`
includes PowerShell commands and the MCP calls that run commands or change a repository;
`PreToolUse(Write, Edit)` includes edits by patch and file writes through MCP.

Separately, a project with the test-author role enabled gets a guard for the test zone
(`test-author-guard.py`, wired in the agent frontmatter): it does not allow changing tests from the implementing role. It is not part of the standard installation.

## Decision journal

Every decision of a hook, a wrapper, and a Git hook is a line in the file
`.harness/.sandboxes/logs/hook-decisions.jsonl` of the main checkout: the time, the AI, the event, the tool, the
session, and the decision. For a stopped action and for a remark, the line also names the rule, the reason, the action
itself without secrets, and the answer of a person. So the journal shows what the hooks stopped and who allowed it.
The prompt of a person does not get into the journal, and the agent cannot change the journal. [`harness health`](../hooks/install-and-update.md#hooks-activity)
shows the totals of a week.

## Policy and audit

At approval, the coordinator pins the digest of the hooks policy. So a profile change is visible as a change of the
contract: a reviewed plan describes one policy while execution runs under another, and this is noticed before
publication, not after.

A human changes the profile by editing the project configuration. An agent cannot change either the hooks settings or
the policy key itself — this is blocked in all profiles. The recovery commands (`ledger lock-status`,
`qa clear-stale-lease`, `batch rewind`, `dispatch cancel`) are not blocked by any profile: otherwise there would be
no way out of a refusal.

## Next

- [Concepts: hooks and profiles](../concepts/hooks.md)
- [CLI](cli.md)
- [Workflow](../guides/workflow.md)
