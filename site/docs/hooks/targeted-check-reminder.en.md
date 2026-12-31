# targeted-check-reminder — reminder about targeted checks

## 1. Name and localization

- **Source hook:** [`targeted-check-reminder`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)
- **Translation:** a reminder at the end of a role turn to read back the targeted checks of the brief.

## 2. Full description

The hook reminds a [role](../backend-orchestration.md) that files changed after its last report and the targeted
checks are not reported. It only warns and works on two events:

- **`PreToolUse(Write|Edit|MultiEdit|NotebookEdit)`** — keeps a touch log of the operation and answers `allow` without output. The record
  `t-<sha256(realpath)[:32]>.json` contains the path, the checkout root, and the kind: `report` for a write to
  `.harness/.sandboxes/scratch/inbox/*.json` (`report_staging_path`), `touch` for everything else. The record
  is created through `O_EXCL` once and does not change.
- **`Stop` and `SubagentStop`** — the end of the role turn. The main agent (coordinator, external worker)
  ends the turn with the `Stop` event, an in-process role subagent with the `SubagentStop` event. The changes are
  the existing log files, except the paths under `.harness/` and `docs/tasks/` and the reports themselves. If
  there are no changes, or the last report of the operation is newer than all changes by `mtime`, the hook stays silent. Otherwise it
  gives `warn` with the code `targeted-checks-unreported` and stdout `{"systemMessage": "<text>"}`: the number of
  files, the worktree, and the requirement to read back the targeted checks of the brief in `checks_run`.

The hook never continues the turn: `Stop` and `SubagentStop` have no `decision: block`, no code `2`, and no
`additionalContext`, and with `stop_hook_active: true` it answers `allow` without output. So there is no cycle.
The hook does not run tests, `make`, or `git`: it only makes a `stat` of the log files.

- **[Profiles](../reference/hooks.md).** `minimal` — the hook does not work: the body does not run, and the log is not written. `standard` and
  `strict` — the log and the reminder.
- **Deduplication.** The subject of the notification is the sorted state `(path, mtime_ns, size)`
  of the changed files and `mtime_ns` of the last report. A repeated `Stop` without new changes stays silent;
  a new edit or a new report changes the digest and gives a new reminder.

### Operation storage

The state of the three ChangeImpact hooks lives in `<project>/.harness/.sandboxes/hook-events/<operation_id>/`.
The hook takes the project root by the location of the module (`.claude/hooks/` of the project); the directory is
gitignored and one-shot. The operation directory contains the notification markers `n-<key>.json` and the touch log
`t-<key>.json`. There are no locks and no read-modify-write: each file is created through `O_EXCL`, so the
behavior is the same on Linux and Windows. The storage is bounded: no more than 64 operation directories (when
a new one is created, the oldest by `mtime` are deleted) and no more than 2048 files in an operation (beyond that, the hook creates no
new records and silently answers `allow`). File names consist only of hex, and the
hook uses no temporary `/tmp` directories and no `fcntl`.

<span id="second-runtime"></span>

### Other AIs {#other-ai}

Every AI has the end of a turn; Claude Code, Codex, and Grok Build also have the end of a subagent
([event table](../concepts/hooks.md#core)). Antigravity and the Grok Build app do not show a person the message
of a hook at the end of a turn, so there the reminder stays only in the stderr of the hook.

Codex, and `grok` with some models, send an edit as an `apply_patch` patch. The log records paths from the
patch body, including both sides of a rename.
At the end of the turn the hook finds the touches by `session_id` and, for a subagent, `agent_id`.

## 3. Contract

- **Input:** The JSON of the event in stdin: `session_id`, `agent_id` (for a subagent), `hook_event_name`;
  `PreToolUse` also carries `cwd` and `tool_input.file_path`, `tool_input.notebook_path` (`NotebookEdit`), or
  a patch in `tool_input.command`. A shell `apply_patch <<'EOF'` call through `Bash` is not logged.
  `Stop` and `SubagentStop` carry `stop_hook_active`.
- **Output:** Code `0` always. The reminder — `systemMessage` in stdout, the first stderr line
  `[targeted-checks-unreported] <text>`, and the verdict `warn` with the field `evidence_ref`; all other
  calls — `allow` without stdout. An internal error — `warn` `internal-error` with empty stdout, so that
  a partial output does not break the `Stop` protocol in Codex.

## Source

[change_impact_hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)

## See also {#see-also}

- [Run and report](../guides/orchestration/run.md): the role report and the `checks_run` field.
- [Verification](../getting-started/settings/orchestration/verification.md): which checks get into the brief.
- [impact-first-touch](impact-first-touch.md): the warning about a risky path in the same operation.
- [Hook policy and profiles](../reference/hooks.md): in which profiles the reminder works.
