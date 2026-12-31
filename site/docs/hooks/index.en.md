# Map of hooks

A hook checks an action of the agent before or after it runs. The map shows which hook makes the check you need,
on which event it fires, and where to read the details. The events have the names of Claude Code; for the other
AIs the core translates them itself. `PreToolUse(Bash)` also includes PowerShell commands and the MCP calls that
run commands or change a repository, and `PreToolUse(Write/Edit)` includes an edit by a patch and a write of
files through MCP.

## Where to start {#start}

| Question | Page |
| --- | --- |
| Why the hooks exist, which AIs are supported, and how scripts are protected | [How hooks work](../concepts/hooks.md) |
| How to set a profile, what a reason code means, and which refusal is final | [Policy and profiles](../reference/hooks.md) |
| A hook stopped an action you need | [Useful commands](../guides/commands.md): `harness allow <code>` |
| How to install, update, and check the hooks | [install-and-update](install-and-update.md) |
| Which project settings the hooks read | [project.json](../getting-started/settings/project.md) |

## Git and branches

| Hook | Event | Purpose |
| --- | --- | --- |
| [block-dangerous-git](block-dangerous-git.md) | `PreToolUse(Bash)` | Blocking of destructive Git commands. |
| [block-direct-master](block-direct-master.md) | `PreToolUse(Bash)`, Git hooks | Prohibition of direct commits and pushes to protected branches (`master`, `main`, `base_branch`, `integration/*`, `release/*`). |
| [block-pr-merge](block-pr-merge.md) | `PreToolUse(Bash)` | Prohibition of automatic PR/MR merge: a human performs the merge. |
| [call-guard](call-guard.md) | a call of `git`, `gh`, `glab` in a script of an AI | The same bans for scripts: a merge, a publication, a push around the hooks. |
| [block-public-attribution](block-public-attribution.md) | `PreToolUse(Bash)` | Blocking of AI attribution in public Git metadata. |
| [check-branch-name](check-branch-name.md) | `PreToolUse(Bash)` | Check of the name of a new branch and of the existence of the related issue (Issue First). |
| [check-worktree-branch-name](check-worktree-branch-name.md) | `PreToolUse(EnterWorktree)` | The same for a branch created together with a worktree. |

## Files, secrets, and environment

| Hook | Event | Purpose |
| --- | --- | --- |
| [protect-files](protect-files.md) | `PreToolUse` (Bash, the file tools, MCP) | An action does not change files outside the project and does not delete the checkout, `.git`, or a worktree of another task. |
| [protect-secrets](protect-secrets.md) | `PreToolUse` (Bash, the file, read, and page tools, MCP), the Git hook `pre-commit` | Keys do not get into the conversation or a commit, do not leave for the network, and are not lost. |
| [check-prompt-secrets](check-prompt-secrets.md) | `UserPromptSubmit` | A warning about a key or a password in the prompt of a person. |
| [block-dangerous-commands](block-dangerous-commands.md) | `PreToolUse(Bash)`, MCP | A stop for commands that Git cannot undo: the system, code from the network, publication, infrastructure, databases, an AI without limits. |

## QA and checks

| Hook | Event | Purpose |
| --- | --- | --- |
| [require-qa-gate](require-qa-gate.md) | `PreToolUse(Bash)` | Blocking of creating a PR/MR without a successful QA. |
| [record-qa-gate-pass](record-qa-gate-pass.md) | called by a skill | Recording of a successful QA gate pass for the current state. |
| [mark-qa-gate-passed](mark-qa-gate-passed.md) | `PostToolUse(Bash)` | Claude Code only: marking of the QA gate pass after the last `qa_gate_commands` command. |
| [check-edited-file](check-edited-file.md) | `PostToolUse` (Bash and the file tools) | A warning about a file that does not parse after an edit. |
| [require-bounded-check](require-bounded-check.md) | `PreToolUse(Bash)` | Bounded output of a full test run through the `test_summary.py` wrapper. |
| [targeted-check-reminder](targeted-check-reminder.md) | `PreToolUse(Write/Edit)`, `Stop`, `SubagentStop` | A reminder at the end of a role turn to read back the targeted checks of the brief. |
| [run-test](run-test.md) | a script, not a hook | An isolated run of one selected test in bubblewrap. |
| [runtime-autostart](../guides/orchestration/operations.md#runtime-autostart) | `PreToolUse(Bash)`, `Stop`, `SubagentStop` | Claude Code only: starts `harness-runtime serve` before a coordinator command and releases it at the end of a turn. |

## Policy and risky paths

| Hook | Event | Purpose |
| --- | --- | --- |
| [protect-hook-policy](protect-hook-policy.md) | `PreToolUse` (Bash and the file tools), `PostToolUse(Bash)` | Protection of the settings and hooks of every AI, the Git hooks, the list of MCP servers, the `hook_policy` and `quality_metrics.mutation` keys, and the `.harness/mutation-waivers.json` file. |
| [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md) | `PreToolUse(Write/Edit)` | Files are written inside the project, and PR and comment bodies only to `.harness/.sandboxes/pr_body/`. |
| [impact-first-touch](impact-first-touch.md) | `PreToolUse(Write/Edit)` | A warning about the first touch of a risky path in an operation. |
| [sensitive-path-recheck](sensitive-path-recheck.md) | `PreToolUse(Write/Edit)`, `strict` profile | A warning about every new edit of a sensitive path. |

## Test-author

| Hook | Event | Purpose |
| --- | --- | --- |
| [test-author-guard](test-author-guard.md) | `PreToolUse` (wired by the agent frontmatter) | The guard hook of the test-author subagent: writes only to the test zone and a run of one test. |
| [test-author-preflight](test-author-preflight.md) | a script, not a hook | A check that test-author can be enabled without losing protection. |

## Auxiliary

| Document | Type | Purpose |
| --- | --- | --- |
| [hook-response](hook-response.md) | core | The single entry `guard.sh`: the rule table, the adapter of every AI, a JSON verdict, and the policy profile. |
| [install-and-update](install-and-update.md) | installation | The merge of the managed entries in the settings of every AI and the checks `hooks.policy` and `hooks.activity`. |
| [`session-start`](call-guard.md) | `SessionStart` | Claude Code only: the wrappers of `git`, `gh`, and `glab` in the `PATH` of the session. |
| [session-context](session-context.md) | `SessionStart`, `SubagentStart`, `PreCompact` | A memo for the model about the branch, the issue, and the bans, the open errors after a compaction of the context, and a message to a person about gaps in the protection. |
| [count-skill-usage](count-skill-usage.md) | `PreToolUse(Skill)` | Accounting of skill calls, best-effort, never blocks. |

<span id="related-documents"></span>

## See also {#see-also}

- [How hooks work](../concepts/hooks.md): the core, the AI adapters, the Git hooks, the wrappers, and permissions.
- [Policy and profiles](../reference/hooks.md): the `hook_policy` key, the reason codes, and the decision journal.
- [Useful commands](../guides/commands.md): `harness allow` and the check of the installation.
- [Project settings](../getting-started/settings/index.md): where to set the profile, the branches, the QA commands, and the test zone.
- [QA gate](../guides/qa-gate.md): how to pass the check that `require-qa-gate` demands.
- [Skills map](../skills/index.md): which skills work together with the hooks.
