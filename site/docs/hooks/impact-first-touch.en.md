# impact-first-touch — first touch of a risky path

## 1. Name and localization

- **Source hook:** [`impact-first-touch`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)
- **Translation:** a warning about the first touch of a risky path in an operation.

## 2. Full description

The hook `PreToolUse(Write|Edit|MultiEdit|NotebookEdit)` only warns. It reads
`tool_input.file_path` (`tool_input.notebook_path` for `NotebookEdit`) and warns when the agent edits, for the first time in an operation, a path whose impact
ChangeImpact does not compute from the [import graph](../concepts/repo-map.md): the build and check configuration (`pyproject.toml`, `uv.lock`,
`Makefile`, `conftest.py`, `.github/*`, `scripts/verify.py`, `scripts/verification/*`) or the catalog of
capabilities and skills (`harness/CAPABILITIES.json`, `skills/*`). The set matches the reasons
`build-config-changed` and `capabilities-or-skills-changed`, for which ChangeImpact demands a full check. The
reason `non-python-file` is not in the set; otherwise every edit of a document would be risky.

The path is compared after `realpath`, relative to the nearest ancestor directory with `.git` (a directory or a
worktree file), in posix form; on Windows the comparison ignores case. The hook
passes a path outside a git checkout without a warning.

The model receives the warning: stdout contains
`{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "<text>"}}` without
`permissionDecision`, so the permission flow does not change. The hook never blocks.

- **[Profiles](../reference/hooks.md).** `minimal` — the hook does not work: the core answers `allow`, the body does not run, and no state
  is written. `standard` and `strict` — `warn` with the code `risky-path-first-touch`.
- **Deduplication.** One notification per path in an operation: this is the first touch, and a repeated edit
  of the same path creates no warning loop. An operation is an agent run: `operation_id` equals the first 32
  hex characters of the sha256 of the array `["hook-operation", session_id, agent_id or ""]`. A role subagent, an external worker,
  and the coordinator get different operations, while a new dispatch, a developer retry, and a repeated role get a new
  operation and a new notification. The marker `n-<key>.json` is created through `O_EXCL`, so exactly one of
  parallel calls warns. The marker also serves as an evidence record: its path is in
  `evidence_ref` of the verdict. The storage and its limits are described in
  [targeted-check-reminder](targeted-check-reminder.md).
- **Internal error.** Unreadable JSON, no `session_id` or edited path, a storage failure,
  and any exception give `warn` `internal-error` with code `0` and empty stdout. The watchdog of the core cuts a
  hanging check 5 seconds before the limit of the AI ([hook-response](hook-response.md)).
- **Codex.** The hook receives native `apply_patch` events and checks the paths in the patch body.
- **Codex limitation.** The hook does not see a shell `apply_patch <<'EOF'` call through the `Bash` tool: the ChangeImpact hooks are not wired to `Bash`, and only the critical [protect-hook-policy](protect-hook-policy.md) parses such a patch. Review and QA check a risky path from such a patch.

## 3. Contract

- **Input:** The JSON of the `PreToolUse` event in stdin: `session_id`, `agent_id` (for a subagent),
  `hook_event_name`, `tool_name`, `tool_input.file_path` (`tool_input.notebook_path` for `NotebookEdit`), `cwd`; the profile comes only from `hook_policy` in
  `.harness/project.json`.
- **Output:** Code `0` always. A first touch of a risky path gives `additionalContext` in stdout and the first
  stderr line `[risky-path-first-touch] <text>`. The last stderr line is the verdict of the core; its field
  `evidence_ref` points to the marker. All other calls give `allow` without stdout.
- **State:** `.harness/.sandboxes/hook-events/<operation_id>/n-<key>.json`; the hook does not run
  tests, `make`, or `git`.

## Source

[change_impact_hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py),
[change_impact.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/repo_map/change_impact.py)

## See also {#see-also}

- [Repo Map](../concepts/repo-map.md): the import graph that the impact is computed from.
- [sensitive-path-recheck](sensitive-path-recheck.md): the stricter check of the `strict` profile.
- [Verification](../getting-started/settings/orchestration/verification.md): how the impact of a change defines the set of checks.
- [Hook policy and profiles](../reference/hooks.md): how to turn on another profile.
