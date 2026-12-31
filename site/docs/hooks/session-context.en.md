# session-context

## 1. Name and localization
- **English name:** session-context (SessionStart, SubagentStart, PreCompact Hook)
- **Translation / Gist:**

```text
A session memo: the model learns the branch, the issue, and the bans before its first action, and the open errors after a compaction of the context. A person learns which part of the protection does not work.
```
## 2. Full description
Without the memo the model would learn about a ban from its first refusal, and after a compaction of the context it would forget what is still broken. So the hook reminds it. The hook refuses nothing and records nothing.

**The memo goes** to the model at the start of a session and to a subagent at its launch. It contains:

- the branch and the issue number from its name; when commits to this branch are not allowed, the advice to create an issue branch and the pattern of its name ([`branch_pattern`](../getting-started/settings/project.md));
- the list of protected branches;
- what only a person does: a PR merge, an edit of the hooks and the AI settings, an answer to a request of a hook;
- the request to take the option from the answer of a hook, not to look for a way around it.

**The open errors** come after a compaction of the context and in a resumed session:

- up to five files that [check-edited-file](check-edited-file.md) warned about and that still do not parse;
- up to five latest actions of this session that the hooks stopped or a person refused. They come from the [decision journal](../reference/hooks.md#decision-journal).

**A person sees a message** at the start of a session when a part of the protection does not work:

- the repository has no Git hooks of the harness, so nothing checks a commit and a push from scripts. `harness health .` names the reason;
- the [wrappers of `git`, `gh`, and `glab`](call-guard.md) are not in `PATH`. Then start the AI with `harness run <AI>`.

What the model of every AI gets:

| AI | Session start | Resumed session | Subagent launch | Before a compaction | After a compaction |
| --- | --- | --- | --- | --- | --- |
| Claude Code | the memo | the memo and the errors | the memo | the memo and the errors in the instructions for the summary | the memo and the errors |
| Codex | the memo | the memo and the errors | the memo | — | the memo and the errors |
| Gemini CLI | the memo | the memo and the errors | — | — | — |
| Antigravity | the memo | the memo | — | — | — |
| Grok Build, the `grok` terminal | — | — | the memo | — | — |
| Grok Build, the app | the memo | — | — | — | — |

A dash means that the AI does not let a hook pass text to the model at that moment. A person sees the message about the protection in every AI except the Grok Build app: there only `harness health` tells about it. A worker does not get the memo, because its brief sets the terms of the task, but it learns about the open errors like an ordinary session.
## 3. Contracts
- **Input (Input/Brief):** The JSON of the event through stdin: the directory `cwd`, the session `session_id`, and the reason of the start `source` (`startup`, `resume`, `clear`, or `compact`).
- **Output (Output/Report):** code `0`. The model gets the memo, and a person gets the message about the protection. Outside a Git repository the hook says nothing.
## Source

[session_context.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/session_context.py), [journal.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/journal.py)

## See also {#see-also}

- [Context Package](../concepts/context.md): what else gets into the context and how to save it.
- [check-edited-file](check-edited-file.md): where the open file errors come from.
- [call-guard](call-guard.md): how to turn the wrappers on when the memo reports a gap.
- [project.json](../getting-started/settings/project.md): the `branch_pattern` field that the memo names.
- [Hook policy and profiles](../reference/hooks.md): the decision journal that the latest refusals come from.
