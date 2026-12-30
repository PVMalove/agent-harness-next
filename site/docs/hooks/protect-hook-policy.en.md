# protect-hook-policy

## 1. Name and localization
- **English name:** protect-hook-policy (PreToolUse and PostToolUse Hook)
- **Translation / Gist:**

```text
Protection of the hooks and mutation QA policies: the agent must not change the hook_policy and quality_metrics.mutation keys, the .harness/mutation-waivers.json file, the hooks settings and directories; a change made by a shell command stops the work until a human decides.
```
## 2. Full description
A critical hook for Bash (`PreToolUse` and `PostToolUse`) and the file tools (`PreToolUse`) (`Write`, `Edit`, `MultiEdit`, `NotebookEdit`, and `apply_patch` of the second runtime). It protects in all profiles (`minimal`, `standard`, `strict`): it blocks an edit by a file tool before the write, and it finds a change made by a shell command right after the command. It does not depend on the role or the environment: `HOOK_PROFILE` and similar variables are not read. A human changes the hook policy (ADR 0024, section 1), and also the mutation QA policy with its list of confirmed equivalent mutants (ADR 0054).

`protect_hook_policy.py` decides on the fail-closed principle: an error inside the module refuses the action. The `reason_code` of the [verdict](hook-response.md) names the reason.

**File tools.** The path from `file_path`/`notebook_path` is resolved through `realpath` relative to the payload `cwd` and compared by its tail. So a symlink to a protected file, a directory symlink, and another checkout or worktree do not change the decision. Letter case of names is not distinguished.
- `.claude/settings*.json`, `.codex/hooks.json`, and everything inside the `.claude/hooks` and `.codex/hooks` directories — block, `agent-config-edit`.
- `.harness/project.json` — an edit is allowed only if the parsed `hook_policy` key is the same before and after it (parsed values are compared, not bytes; a missing key is also a value). If the key is added, changed, or removed — `hook-policy-changed`. If the JSON before or after the edit does not parse, is not an object, or contains a duplicate key, or if the result of the edit cannot be computed in advance (`old_string` is not found or is ambiguous, `NotebookEdit`) — `hook-policy-unparseable`. The `quality_metrics.mutation` key is compared the same way, but a change of it is a block with `hook-policy-protected`. An edit of other keys is allowed.
- `.harness/mutation-waivers.json` — creating, editing, and deleting it is a block, `hook-policy-protected`. The file tools may edit a file with the same name outside the `.harness` directory.

**Bash: the hook checks the result of a command, not its text.** A shell can express the same write in endless ways, so the hook does not parse the command. It compares the protected values before and after it:

1. Each session has one snapshot, which the hook writes before a command: SHA-256 digests of the keys `hook_policy` and `quality_metrics.mutation`, of the file `.harness/mutation-waivers.json`, of `.codex/hooks.json` and `.agents/hooks.json`, of the keys `hooks`, `env`, and `disableAllHooks` in `.claude/settings*.json`, and of every file in the directories `.claude/hooks` and `.codex/hooks`, with the executable bit of these files. The snapshot covers the project root and every checkout from which the session ran commands (for example, the worktree of a ticket). It lies in the Git directory of the project, `.git/harness-hook-state/`. Without a Git directory, it lies in `.harness/.sandboxes/harness-hook-state/`.
2. After the command, the hook compares the snapshot with the files. If a protected value has changed, the hook answers with the block `hook-policy-changed` and names the change. The command has already run, so the agent must stop and report it to the human. The hook does not roll the files back.
3. Before the next command of the same session, the hook asks for manual confirmation once (`ask` in Claude Code). After the answer, the new state of the files is the baseline.

`PostToolUse` does not arrive after a failed command, and in Codex, Gemini, and Antigravity the hook is not wired to this event. So the next Bash call always checks the snapshot: this also finds a change that a failed or background command made. Outside Claude Code the hook answers with one block instead of a question. The hook deletes the snapshots of sessions that have not worked for more than one day.

**An answer for a person.** Only a person answers an [approval request](hook-response.md). The hook stops the command `harness allow` under any name of the CLI and the script that sends an answer of the Console before they run, with the code `self-approval`. File tools do not edit the request directory in the user state directory (`~/.local/state/harness/approvals`).

An edit of unprotected keys of `.harness/project.json`, the `permissions` key of the settings, a read of the files, and a mention of their names in a command do not stop the work.

**apply_patch of the second runtime.** The second runtime sends a file edit as `tool_name: "apply_patch"` with the patch body in `tool_input.command`. The `apply_patch_payload.py` adapter parses the patch the same way as the runtime does (a heredoc wrapper `<<EOF`, spaces around the markers, `*** Environment ID:`, `*** End of File`, `*** Move to:`) and turns the header paths `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:` into absolute paths from the payload `cwd`. Each path gets the same decision as `Write`/`Edit`. A patch for several files is blocked if even one path is blocked. For `.harness/project.json`, the protected keys before and after are computed by the runtime's semantics: for Add, the patch content; for Delete and for Move away from the file, the file no longer exists; for Update, the applied chunks (a search for lines tolerant of spaces and typographic characters, as in the runtime). An Update whose lines are not found in the file is `hook-policy-unparseable`. A patch that the runtime itself would reject (no `*** Begin Patch`/`*** End Patch`, an empty path, an empty Update, junk after `*** End Patch`), and a `tool_input.command` that is not a string, is blocked as `apply-patch-unparseable` with a remedy: which patch format to send. A Delete or Move of `.harness/project.json` without the protected keys is allowed: the keys do not change.

**apply_patch in Bash.** The same adapter parses the shell form `[cd <directory> &&] apply_patch <<'EOF'`, and the hook checks each operation before the run like the patch above. A body of this form that does not parse gives `apply-patch-unparseable`. A patch in a command of another form is checked by its result, like any command.

Remaining limitations. A change through a shell is visible only after the command, and the command itself can delete the snapshot: the hook protects from a mistake of the agent, not from a malicious process with the rights of the user. When the snapshot cannot be written, there is nothing to compare, and the command passes. An edit that a human makes during the session of the agent, and a switch to a branch with other hook settings, are reported once as a change too. The hook does not protect a waivers file at another path from `quality_metrics.mutation.waivers_path`.

## 3. Contracts
- **Input (Input/Brief):** The `PreToolUse` or `PostToolUse` JSON payload through stdin: `tool_name`, `tool_input` (`command`, or `file_path`/`notebook_path` with the edit content; for `apply_patch`, the patch is in `command`), `cwd`, and, for the snapshot, `hook_event_name` and `session_id`.
- **Output (Output/Report):**
  - **Allow:** code `0` and an empty stderr.
  - **Manual confirmation:** only `hook-policy-changed` before the next command in Claude Code: code `0`, the verdict `ask`, and JSON `hookSpecificOutput.permissionDecision: "ask"` in stdout. For the other AIs this is a refusal. Other reasons never ask.
  - **Block:** code `2`, a message with the prefix `[reason_code]` in stderr, and the verdict `block`. Codes: `hook-policy-changed`, `hook-policy-unparseable`, `agent-config-edit`, `apply-patch-unparseable` (the `apply_patch` patch does not parse), `self-approval` (the agent answers a request instead of a person), `hook-policy-protected` (the edit changes `quality_metrics.mutation` or `.harness/mutation-waivers.json`, the payload is not parsed or has neither a path nor a command, the module gave no decision). All are registered in `harness/orchestration/system_fields.v1.json` (`hook.reason_code`).
## Source

[protect_hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_hook_policy.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py), [approvals.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/approvals.py)
