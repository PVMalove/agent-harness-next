# Hook policy and profiles {#hooks}

This page is the contract of the hooks: the policy key, what each profile changes, the reason codes of a
refusal, a one-time permission, and the decision journal. The page
[Hooks and profiles](../concepts/hooks.md) explains why the hooks exist and how they work. The
[map of hooks](../hooks/index.md) describes the events, the input, and the output of each hook.

## The hook_policy key {#hook-policy}

The profile is set only in the file `.harness/project.json`. Environment variables and tool parameters do not
affect it.

```json
{
  "hook_policy": {
    "profile": "standard",
    "escalations": [
      {"profile": "strict", "paths": ["migrations/**"]},
      {"profile": "strict", "roles": ["review", "qa"]}
    ]
  }
}
```

- **The profile** is `minimal`, `standard`, or `strict`. Without the key, `standard` applies. When the file or
  the key cannot be read, the hooks apply `strict`.
- **An escalation** raises the profile for paths, for roles, or for a combination of them. `harness health`
  rejects an escalation weaker than the base profile.
- **Where an escalation applies.** The coordinator checks its conditions and applies the profile to the
  matching paths and roles. A hook does not know the role and the paths of a command, so it takes the
  strictest of the base profile and all escalations.

The [project settings](../getting-started/settings/project.md) list all fields and limits.

## Profiles {#profiles}

| Behavior | `minimal` | `standard` | `strict` |
| --- | --- | --- | --- |
| Critical guards | yes | yes | yes |
| A full check run with unbounded output: [require-bounded-check](../hooks/require-bounded-check.md) | warning | blocks | blocks |
| First touch of a risky path: [impact-first-touch](../hooks/impact-first-touch.md) | no | warning | warning |
| Unreported targeted checks: [targeted-check-reminder](../hooks/targeted-check-reminder.md) | no | warning | warning |
| Check of a file right after an edit: [check-edited-file](../hooks/check-edited-file.md) | no | warning | warning |
| Every edit of a sensitive path: [sensitive-path-recheck](../hooks/sensitive-path-recheck.md) | no | no | warning |
| High-risk boundary in the coordinator | no | no | refusal |

**The high-risk boundary** works in the coordinator, not in a hook. Under `strict` it refuses with the error
`strict_impact_unknown` when a change touches a sensitive path and the verification plan does not prove its
impact. This protects the start of review and QA, `qa run`, and the publication. The page about the
[hook core](../hooks/hook-response.md) lists the conditions.

<span id="critical-guards"></span>
<span id="hooks-table"></span>

## Critical guards and reason codes {#rules}

The critical guards block in every profile, including `minimal`. A refusal always names the reason code. The
code decides whether a person can allow the action once:

| Hook | Reasons that a person can lift | Final refusal |
| --- | --- | --- |
| [block-direct-master](../hooks/block-direct-master.md) | — | `direct-commit`, `direct-commit-unresolved` |
| [block-pr-merge](../hooks/block-pr-merge.md) | — | `pr-merge` |
| [protect-hook-policy](../hooks/protect-hook-policy.md) | `mcp-config-edit` | `agent-config-edit`, `hook-policy-changed`, `hook-policy-protected`, `hook-policy-unparseable`, `self-approval`, `apply-patch-unparseable` |
| [protect-secrets](../hooks/protect-secrets.md) | `secret-access`, `secret-in-commit` | `secret-leak` |
| [protect-files](../hooks/protect-files.md) | `outside-workspace`, `project-loss` | — |
| [block-dangerous-commands](../hooks/block-dangerous-commands.md) | `system-change`, `remote-code`, `publication`, `infrastructure-change`, `data-loss`, `unrestricted-agent` | — |
| [block-dangerous-git](../hooks/block-dangerous-git.md) | `dangerous-git`, `branch-force-delete` | — |
| [require-qa-gate](../hooks/require-qa-gate.md) | `qa-gate-missing` | — |
| [block-public-attribution](../hooks/block-public-attribution.md) | `public-attribution`, `public-metadata-file-unreadable` | — |
| [check-branch-name](../hooks/check-branch-name.md) | `branch-name` | — |
| [check-worktree-branch-name](../hooks/check-worktree-branch-name.md) | `worktree-branch-name` | — |
| [block-scratch-outside-docs-tasks](../hooks/block-scratch-outside-docs-tasks.md) | `scratch-location`, `pr-body-location` | `apply-patch-unparseable` |

- A failure of any critical guard gives the final refusal `internal-error`.
- The hook gives the reason `hook-policy-changed` after a command that has already changed a protected file.
  Before the next command, Claude Code asks the person once whether they know about the change; the other AIs
  get one refusal.
- `require-bounded-check` is not critical: in `standard` and `strict` it blocks with the reasons
  `unbounded-check` and `hook-check-crashed`, and a person can lift both.
- `check-worktree-branch-name` works only in Claude Code: the other AIs have no such tool.
- A separate [test-author-guard](../hooks/test-author-guard.md) limits the test-author subagent. It lets the
  subagent write only to the test zone and run one selected test. The installation copies the file of the
  guard, and the agent description wires it, so the profile does not affect it.

## One-time permission: harness allow {#allow}

```bash {.ah-code-wrap}
harness allow <code>
```

The code of the request, for example `bxyt-q5av`, comes in the answer of the hook. The command has no other
arguments. It shows the AI, the directory, the tool, the action without secrets, and the reason, and then asks
«Разрешить один раз? да/нет» (Allow once? yes/no); it accepts `да`, `yes`, `y`, `нет`, `no`, and `n`. The
answer "no" is recorded too.

| What | How long it works |
| --- | --- |
| The request | one day: you can allow or deny it during this time |
| The answer of a person | 10 minutes, once, for the same action in the same session and the same directory |
| The allowed command | until the command ends or this AI starts its next command, but no longer than an hour |
| The wait of a worker for an answer | up to 5 minutes; if the person did not answer, the next refusals do not wait |

The command needs the terminal of a person: a process that an AI started gets a refusal. Nobody can allow an
action in a container. The permission covers the whole command, so the [wrappers](../hooks/call-guard.md) and the
Git hooks inside it do not ask again.

The Git hooks ask the person who runs Git in the terminal, `[y/N]`. The consent lasts 10 minutes; without a
terminal, Git stops the command.

## Decision journal {#decision-journal}

Every decision of a hook, a wrapper, and a Git hook is a line in the file
`.harness/.sandboxes/logs/hook-decisions.jsonl` of the main checkout: the time, the AI, the event, the tool, the
session, and the decision. For a stopped action and for a remark, the line also names the rule, the reason, the
beginning of the action without secrets, and the answer of a person. So the journal shows what the hooks stopped
and who allowed it. The prompt of a person does not get into the journal, and the agent cannot change the journal.
A file larger than 4 MB becomes `hook-decisions.jsonl.1`, and a new file continues the journal.

## The check in harness health {#health}

| Check | What it shows |
| --- | --- |
| `hooks.policy` | The profile and its source, the hook files, the wiring of the critical guards for every AI, the differences from the template |
| `hooks.activity` | Whether the hooks answer to the trial commands, how many actions they stopped in 7 days by the journal, which AI has never run them |
| `harness health . --hook <hook_id>` | One hook: the source and the installed file, the events of every AI, and the last decision |

The page about [hook installation and update](../hooks/install-and-update.md#hooks-activity) describes how to
read the result and how to fix the errors.

<span id="policy-and-audit"></span>

## Policy and audit {#audit}

At approval, the coordinator pins the digest of the hook policy in the brief. So a profile change is visible as a
change of the contract: when the reviewed plan describes one policy and the execution runs under another, this is
noticed before publication.

A person changes the profile by editing the project configuration. The agent cannot change either the hook settings
or the policy key: this is blocked in all profiles. No profile blocks the
[recovery](../guides/orchestration/recovery.md) commands (`ledger lock-status`, `qa clear-stale-lease`,
`batch rewind`, `dispatch cancel`): otherwise there would be no way out of a refusal.

<span id="next"></span>

## See also {#see-also}

- [project.json](../getting-started/settings/project.md): the `hook_policy` fields and the other settings that the hooks depend on.
- [Map of hooks](../hooks/index.md): the events and the purpose of each hook.
- [Hook installation and update](../hooks/install-and-update.md): the settings files of every AI, the Git hooks, and the `health` checks.
- [Useful commands](../guides/commands.md): when to run `harness allow` and `harness health`.
- [CLI](cli.md): the other `harness` commands.
- [Troubleshooting](../guides/troubleshooting.md): how to handle frequent refusals.
