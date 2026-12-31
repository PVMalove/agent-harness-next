# Hooks and profiles

Hooks turn the rules of the process into checks that fire before the action. An agent can forget a rule
that is only written in words; a hook returns a refusal before the command runs. This page explains how
the checks are built and how to work with them. The exact contract is in the
[hooks reference](../reference/hooks.md), and every single hook is on the [map of hooks](../hooks/index.md).

## Why {#why}

**Forbidding dangerous operations.** A direct commit or push to a protected branch, a pull request merge, and a
destructive history operation lead to a state that one command cannot roll back. Git cannot restore files
outside the project, a database, the cloud, or a released package at all. A hook checks the command before
it runs and refuses.

**Protecting secrets.** A key that the agent has read stays in the conversation and the logs. A hook does
not show the values of keys to the model and does not let them leave for the network, but it does not get
in the way of work with the settings themselves: `grep PORT .env` passes, `cat .env` does not.

**Protecting the process.** A PR without a passed QA looks ready although nobody checked it. A hook does not
let you open a PR until [`/qa-gate`](../guides/qa-gate.md) passes for the current state of the code.

**Protecting metadata.** Traces of an automated executor in the commit history and in the change description
stay forever and change the authorship of the work. A hook blocks them before publication.

<span id="the-same-rules-for-every-ai"></span>

## One core for every AI {#core}

The settings of every AI call the same command, and it starts the shared core. An adapter translates the
event of its AI into a common form, one rule table checks the action, and the adapter answers in the form
that this AI understands. So the decision depends neither on the AI nor on the way: a Bash or PowerShell
command, an ordinary write, a patch, and an MCP call are checked in the same way. When an action breaks
several rules, the strictest decision applies.

Different AIs report different moments of the work. This decides which hints they get, but every AI has the
check before an action:

| Moment | Claude Code | Codex | Gemini CLI | Antigravity | Grok Build, the `grok` terminal | Grok Build, the app (formerly Cursor) |
| --- | --- | --- | --- | --- | --- | --- |
| Before an action | yes | yes | yes | yes | yes | yes |
| After an action | yes | yes | yes | yes | yes | yes |
| End of a turn | yes | yes | yes | yes | yes | yes |
| Session start | yes | yes | yes | yes | yes | yes |
| Prompt of a person | yes | yes | yes | yes | — | — |
| Subagent launch | yes | yes | — | — | yes | — |
| Subagent end | yes | yes | — | — | yes | yes |
| Before a context compaction | yes | — | — | — | — | — |

The settings files, the native names of the events, and the particulars of every AI are on the page about
[hook installation and update](../hooks/install-and-update.md).

The same rules check the workers of the [orchestration](../backend-orchestration.md): a worker does not
start without installed hooks.

## Scripts: Git hooks and command wrappers {#scripts}

A rule sees the command of the model, while `make release` hides the real actions. So the check has two
more layers:

- **Git hooks.** Git itself checks a commit and a push to a protected branch and a secret in a commit. The
  Git hooks work for any AI, in a script, and for a person, but they ask the person in the terminal instead
  of stopping them. `harness init` and `harness update` install them.
- **Wrappers of `git`, `gh`, and `glab`.** The [wrappers](../hooks/call-guard.md) stop a PR merge, a
  publication, and a push around the hooks inside a script. They are on at once in Claude Code and for
  workers; start the other AIs with `harness run <AI>`. There are no wrappers on Windows.

All these checks protect from a mistake of the agent on your machine. Branch protection on the GitHub or
GitLab server gives the final ban of a direct push and a merge.

## When you need the stopped action {#approval}

<span id="when-you-need-the-stopped-action"></span>

A refusal names a safe option, and the agent usually takes it. If you need exactly the stopped
operation, for example `git reset --hard`, a person allows it once. Where to answer depends on the session:

- **A Claude Code session.** The agent repeats the action, and Claude Code asks the question in the session.
- **A worker.** The request appears in the [console](../demo/index.md) among the pending decisions. The hook
  waits up to 5 minutes for the answer, so the worker goes on right after the permission.
- **Any session.** The answer of the hook contains a ready command `harness allow <code>`. Run it in your own
  terminal, answer "да" (yes), and the agent repeats the action. The
  [useful commands](../guides/commands.md) have an example.

The permission lasts 10 minutes, works once, and covers only the same action in the same session and the same
directory. The agent cannot answer the request for you.

This way cannot merge a PR, push a commit to a protected branch, change the hooks, or send a secret: a person
does that themselves. The [rule table](../reference/hooks.md#rules) shows which reasons of a refusal a person
can lift.

<span id="hints-before-and-after-an-action"></span>

## Hints before and after an action {#hints}

It is cheaper to prevent a mistake than to stop it. So hooks work not only before a command:

- at the start of a session the model learns the branch, the issue, and the bans, and a person learns which
  part of the protection does not work. After a compaction of the context, Claude Code and Codex get this
  memo again, now with the open errors. Not every AI can pass it to the model: in the `grok` terminal only
  subagents see it. A [table](../hooks/session-context.md) shows what each AI gets;
- when the prompt of a person contains a key or a password, a hook [advises](../hooks/check-prompt-secrets.md)
  to replace it and tells the model not to repeat it;
- the model [learns at once](../hooks/check-edited-file.md), not from CI, about a file that does not parse after
  an edit;
- Git stops a commit that adds a [secret](../hooks/protect-secrets.md), because nobody can remove it from the
  history later.

<span id="three-profiles"></span>

## Three profiles {#profiles}

A profile sets the strictness of the behavioral checks: how many warnings, repeated checks, and refusals
the work gets.

- `minimal`: critical guards only. It suits quick edits in a personal project.
- `standard`: the default mode. Critical guards, a bounded run of checks, and reminders.
- `strict`: adds a repeated check of sensitive paths and a refusal at high-risk boundaries.

No profile weakens the critical guards, including `minimal`. Strictness changes the number of
hints and repeated checks, but the ban of a dangerous action stays.

A person sets the profile in [`project.json`](../getting-started/settings/project.md). The agent can change
neither it nor the hook settings: such edits are blocked in every profile.

<span id="policy-as-a-contract"></span>

## A hook failure is not a permission {#failures}

When a critical guard breaks or hangs, the action does not run. The other rules only warn on a failure, so an
error of a hint does not stop the work. The action is also refused when the machine has no suitable Python or
the core is damaged.

It is worse when the hooks do not start at all: the AI silently works without protection until you confirm in
it that you trust the project folder. `harness health .` shows this. The command runs the hooks of every AI on
a trial copy, shows how many actions they stopped in a week, and names the AIs whose hooks
[have never run](../hooks/install-and-update.md#hooks-activity). While the hooks of an AI are not connected, the
Git hooks and the checks of the coordinator give the critical protection.

Every decision stays in the [journal](../reference/hooks.md#decision-journal) together with the answer of a
person, so you can see later what was stopped and who allowed it.

<span id="next"></span>

## See also {#see-also}

- [Hooks reference](../reference/hooks.md): the `hook_policy` key, the reason codes, the lifetimes of permissions, and the journal format.
- [Map of hooks](../hooks/index.md): what each hook does and on which event.
- [Useful commands](../guides/commands.md): how to answer a hook request and check the installation.
- [Project settings](../getting-started/settings/project.md): the profile, escalations, `branch_pattern`, and `qa_gate_commands`.
- [Web console](../demo/index.md): pending decisions, the state of the hooks, and diagnostics.
- [Troubleshooting](../guides/troubleshooting.md): what to do when a hook refuses or does not start.
