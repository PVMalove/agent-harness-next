# Map of hooks

The hook rules of Harness Next: what each hook intercepts, what the contract of the input and the output is, and where the source lives.
Every managed hook answers with a single JSON verdict ([hook-response](hook-response.md)) and obeys the policy profile
of the project; the profile does not turn critical guards off. A person can
[allow a stopped action once](../concepts/hooks.md#when-you-need-the-stopped-action). Only the refusals of
`block-direct-master`, `block-pr-merge`, `protect-hook-policy` (except the list of MCP servers), and the
refusal of `protect-secrets` to send a secret are final.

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
| [mark-qa-gate-passed](mark-qa-gate-passed.md) | `PostToolUse(Bash)` | Marking of the QA gate pass after the last `qa_gate_commands` command. |
| [check-edited-file](check-edited-file.md) | `PostToolUse` (Bash and the file tools) | A warning about a file that does not parse after an edit. |
| [require-bounded-check](require-bounded-check.md) | `PreToolUse(Bash)` | Bounded output of a full test run through the `test_summary.py` wrapper. |
| [targeted-check-reminder](targeted-check-reminder.md) | `PreToolUse(Write/Edit)`, `Stop`, `SubagentStop` | A reminder at the end of a role turn to read back the targeted checks of the brief. |
| [run-test](run-test.md) | a script, not a hook | An isolated run of one selected test in bubblewrap. |
| [runtime-autostart](../guides/orchestration/operations.md#runtime-autostart) | `PreToolUse(Bash)`, `Stop`, `SubagentStop` | Claude Code only: starts `harness-runtime serve` before a coordinator command and releases it at the end of a turn (ADR 0031). |

## Policy and risky paths

| Hook | Event | Purpose |
| --- | --- | --- |
| [protect-hook-policy](protect-hook-policy.md) | `PreToolUse` (Bash and the file tools), `PostToolUse(Bash)` | Protection of the settings and hooks of every AI, the Git hooks, the list of MCP servers, the `hook_policy` and `quality_metrics.mutation` keys, and the `.harness/mutation-waivers.json` file. |
| [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md) | `PreToolUse(Write/Edit)` | Task drafts are written only to `docs/tasks/` inside the project. |
| [impact-first-touch](impact-first-touch.md) | `PreToolUse(Write/Edit)` | A warning about the first touch of a risky path in an operation. |
| [sensitive-path-recheck](sensitive-path-recheck.md) | `PreToolUse(Write/Edit)`, `strict` profile | A warning about every new edit of a sensitive path. |

## Test-author

| Hook | Event | Purpose |
| --- | --- | --- |
| [test-author-guard](test-author-guard.md) | `PreToolUse` (wired by the agent frontmatter) | The guard hook of the test-author subagent: exactly three kinds of allowed calls. |
| [test-author-preflight](test-author-preflight.md) | a script, not a hook | A check that test-author can be enabled without losing protection. |

## Auxiliary

| Document | Type | Purpose |
| --- | --- | --- |
| [hook-response](hook-response.md) | core | The single entry `guard.sh`: the rule table, the adapter of every AI, a JSON verdict, and the policy profile. |
| [install-and-update](install-and-update.md) | installation | The merge of the managed entries in the settings of every AI and the checks `hooks.policy` and `hooks.activity`. |
| [session-start](call-guard.md) | `SessionStart` | Claude Code only: the wrappers of `git`, `gh`, and `glab` in the `PATH` of the session. |
| [session-context](session-context.md) | `SessionStart`, `SubagentStart`, `PreCompact` | A memo for the model about the branch, the issue, and the bans, the open errors after a compaction of the context, and a message to a person about gaps in the protection. |
| [count-skill-usage](count-skill-usage.md) | `PreToolUse(Skill)` | Accounting of skill calls, best-effort, never blocks. |

## Related documents

- Skills and pipeline roles: [skills map](../skills/index.md)
- Agents and guides: [agents map](../agents/index.md)
- Hook reference: [reference/hooks](../reference/hooks.md)
