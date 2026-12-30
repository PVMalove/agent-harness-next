# Hooks and profiles

You can write some process rules in words, but words do not execute. Hooks turn such
rules into checks that fire before the action: the agent cannot "forget" the rule, because the
tool returns a refusal before the command runs.

## Why

**Forbidding dangerous operations.** A direct commit or push to a protected branch, a pull request merge, a
destructive history operation — all of these lead to a state that one command cannot roll back. Git cannot restore files
outside the project, a database, the cloud, or a released package at all. A hook checks the command before it runs and
refuses.

**Protecting secrets.** A key that the agent has read stays in the conversation and the logs. A hook does not show the
values of keys to the model and does not let them leave for the network, but it does not get in the way of work with the
settings themselves: `grep PORT .env` passes, `cat .env` does not.

**Protecting the process.** Publishing a PR without a passed QA makes the check worthless: the PR looks ready, but
in fact it was not verified. A hook does not let you open a PR until the quality run for the current tree passes.

**Protecting metadata.** Traces of an automated executor in the commit history and in the change description
stay forever and change the authorship of the work. A hook blocks them before publication.

## Three profiles

A profile sets the behavioral strictness: how many warnings, repeated checks, and refusals
the work gets.

- `minimal` — critical guards only. It suits quick edits in a personal project.
- `standard` — the default base mode: critical guards, a bounded run of checks, and
  reminders.
- `strict` — adds a repeated check of sensitive paths and a refusal at high-risk boundaries.

No profile weakens the critical guards, including `minimal`. Strictness changes the number of
hints and repeated checks, not whether a dangerous action is forbidden.

## The same rules for every AI

One rule table checks Claude Code, Codex, Gemini CLI, Antigravity, and Grok Build: the `grok` terminal and
the app, formerly Cursor. An adapter translates the event of its AI into a common form, so the decision does
not depend on how the action is done: a Bash or PowerShell command, an ordinary write, a patch, or an MCP
call. The same rules check workers: a worker does not start without installed hooks.

**Scripts are checked too.** A rule sees the command of the model, while `make release` hides the real
actions. So Git itself also checks a commit and a push to a protected branch: the Git hooks work for any
AI, in a script, and for a person, but they ask the person instead of stopping them. The
[wrappers of `git`, `gh`, and `glab`](../hooks/call-guard.md) stop a merge of a PR, a publication, and a
push around the hooks: they are on in Claude Code and for workers, and the other AIs need a start with
`harness run <AI>`.

**`harness health` shows whether the hooks work.** The command runs the hooks of every AI on a trial copy,
shows how many actions they stopped in a week, and names the AIs whose hooks
[have never run](../hooks/install-and-update.md#hooks-activity): usually such an AI does not trust the
project folder. While the hooks of an AI are not connected, the runtime and coordinator process checks
provide the critical protection.

## When you need the stopped action

A refusal names a safe option, and the agent usually takes it. If you need exactly the stopped
operation, for example `git reset --hard`, a person allows it once:

- in a Claude Code session, by answering the question that appears when the agent repeats the action;
- for a worker, by answering the request in the Console while the hook waits up to 5 minutes;
- in any session, by running the command `harness allow <code>` from the answer of the hook in their own
  terminal.

The permission lasts 10 minutes and covers only this action. It cannot merge a PR, push a commit to a
protected branch, change the hooks, or send a secret: a person does that themselves.

## Hints before and after an action

It is cheaper to prevent a mistake than to stop it. So hooks work not only before a command:

- at the start of a session the model learns the branch, the issue, and the bans, and a person learns which part of
  the protection does not work. After a compaction of the context the model gets this
  [memo](../hooks/session-context.md) again, now with the open errors;
- when the prompt of a person contains a key or a password, a hook [advises](../hooks/check-prompt-secrets.md) to
  replace it and tells the model not to repeat it;
- the model [learns at once](../hooks/check-edited-file.md), not from CI, about a file that does not parse after an
  edit;
- Git stops a commit that adds a [secret](../hooks/protect-secrets.md), because nobody can remove it from the
  history later.

Every decision stays in the [journal](../reference/hooks.md#decision-journal) together with the answer of a person.

## Policy as a contract

- The profile is read only from `.harness/project.json`. Environment variables and tool parameters
  do not change it.
- The agent cannot change the hook settings or the policy key: these edits are blocked in all
  profiles. A human changes the policy.
- You can raise the profile for individual paths and roles by escalation; you cannot lower it.
- The hook response is structured: an identifier, the profile, the decision `allow`/`warn`/`block`, a reason
  code, a ready recommendation, and a link to the evidence. A critical hook blocks on an internal error;
  a behavioral hook allows and writes diagnostics.

At approval, the policy digest is pinned. So a profile change does not pass unnoticed: the plan was
agreed under one policy, and execution runs under another, and this is visible before publication.

## Next

- [Hooks reference](../reference/hooks.md)
- [Architecture overview](../architecture/overview.md)
