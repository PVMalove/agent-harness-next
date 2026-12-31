# protect-hook-policy

## 1. Name and localization
- **English name:** protect-hook-policy (PreToolUse and PostToolUse Hook)
- **Translation / Gist:**

```text
Protection of the settings that the hooks themselves depend on: the agent does not change the settings and hooks of any AI, the Git hooks, the hooks and mutation QA policies, and does not answer a request instead of a person.
```
## 2. Full description
A critical hook for Bash (`PreToolUse` and `PostToolUse`), the file tools, and MCP (`PreToolUse`). It works in all profiles (`minimal`, `standard`, `strict`): it blocks an edit of a protected file before the write, and it finds a change that a started script made right after the command. The decision does not depend on the role or the environment: the hook does not read `HOOK_PROFILE` and similar variables. A human changes the [hook policy](../reference/hooks.md), and also the [mutation QA](../guides/mutation-qa.md) policy with its list of confirmed equivalent mutants.

`protect_hook_policy.py` decides on the fail-closed principle: an error inside the module refuses the action. The `reason_code` of the [verdict](hook-response.md) names the reason.

**What is protected.**

| Files | What is prohibited | Code |
| --- | --- | --- |
| Claude Code: `.claude/settings*.json`, `.claude/hooks/`, `.claude.json` | Any edit | `agent-config-edit` |
| Codex: `.codex/config.toml`, `.codex/hooks.json`, `.codex/hooks/`, `.codex/rules/` | Any edit | `agent-config-edit` |
| Gemini CLI: `.gemini/settings.json`, `.gemini/trustedFolders.json`, `.gemini/hooks/`, `.gemini/policies/` | Any edit | `agent-config-edit` |
| Antigravity: `.agents/hooks.json`, `.gemini/antigravity-cli/settings.json` | Any edit | `agent-config-edit` |
| Grok Build, the terminal: in `.grok/`, the files `config.toml`, `hooks/`, `hooks-paths`, `disabled-hooks`, `managed_config.toml`, `requirements.toml`, `sandbox.toml`, `trusted_folders.toml` | Any edit | `agent-config-edit` |
| Grok Build, the app: in `.cursor/`, the files `hooks.json`, `hooks/`, `permissions.json`, `sandbox.json`, `cli.json`, `cli-config.json` | Any edit | `agent-config-edit` |
| Git: `.git/config`, `.git/config.worktree`, and `.git/hooks/`, also of a submodule and a worktree | Any edit | `agent-config-edit` |
| Wiring of the hooks: `.harness/runtime-events.json`, `.claude/agents/test-author.md` | Any edit | `agent-config-edit` |
| `.harness/project.json` | A change of the `hook_policy` key | `hook-policy-changed` |
| `.harness/project.json` | A change of the `quality_metrics.mutation` key | `hook-policy-protected` |
| `.harness/mutation-waivers.json` | Any edit | `hook-policy-protected` |
| The [decision journal](../reference/hooks.md#decision-journal) `.harness/.sandboxes/logs/hook-decisions.jsonl` | Any edit | `hook-policy-protected` |
| [`.mcp.json`](../getting-started/settings/integrations.md) and `.cursor/mcp.json`: programs that the AI starts by itself | An edit without an approval | `mcp-config-edit` |
| The request directory `~/.local/state/harness/approvals` | Any edit | `self-approval` |

A person can [allow once](../concepts/hooks.md#approval) an edit of a list of MCP servers; the other refusals are final.

The hook resolves the path through `realpath` relative to the payload `cwd` and compares it by its tail. So a symlink to a protected file, a directory symlink, another checkout or worktree, and the home directory do not change the decision. The hook does not distinguish letter case of names. The exception is a project in a temporary directory, for example a trial repository in `/tmp`: the agent created it, so its settings are free too.

**File tools.** An edit of `.harness/project.json` is allowed only if the parsed keys `hook_policy` and `quality_metrics.mutation` are the same before and after it. The hook compares parsed values, not bytes; a missing key is also a value. The hook gives the code `hook-policy-unparseable` if the JSON before or after the edit does not parse, is not an object, or contains a duplicate key, or if the result of the edit cannot be computed in advance (`old_string` is not found or is ambiguous, `NotebookEdit`). An edit of other keys is allowed, and so is a file with the name `mutation-waivers.json` outside the `.harness` directory.

**Commands: first the files that the command names.** Before the run, the hook parses the command and finds which files it writes and deletes and whose permissions it changes (`file_effects.py`). So `echo '{}' > .claude/settings.json`, `sed -i … .codex/config.toml`, `chmod -x .claude/hooks/guard.sh`, `rm -rf .claude`, and `find .claude -name '*.sh' -delete` do not run. The hook also stops the commands that turn the hooks off without an edit of a file: `git config core.hooksPath …` and `harness uninstall` of the own project. A read (`cat .claude/settings.json`, `git config --get core.hooksPath`) is allowed.

**Then the result of the command.** A script changes files in a way that the parser does not see: a shell can express the same write in endless ways. So the hook also compares the protected values before and after the command:

1. Each session has one snapshot, which the hook writes before a command: SHA-256 digests of the keys `hook_policy` and `quality_metrics.mutation`, of the file `.harness/mutation-waivers.json`, and of the AI files from the table, with the executable bit of these files. In `settings*.json` it takes only the keys that decide which hooks run: `hooks`, `env`, `disableAllHooks`, and `hooksConfig`. The snapshot has no Git settings and no `.mcp.json`, because Git itself and the installers change them. The snapshot covers the project root and every checkout from which the session ran commands (for example, the worktree of a ticket). It lies in the Git directory of the project, `.git/harness-hook-state/`. Without a Git directory, it lies in `.harness/.sandboxes/harness-hook-state/`.
2. After the command, the hook compares the snapshot with the files. If a protected value has changed, the hook answers with the block `hook-policy-changed` and names the change. The command has already run, so the agent must stop and report it to the human. The hook does not roll the files back.
3. Before the next command of the same session, the hook asks for manual confirmation once (`ask` in Claude Code). After the answer, the new state of the files is the baseline.

In Claude Code `PostToolUse` does not arrive after a failed command. So the next Bash call checks the snapshot too: this finds a change that a failed or background command made. Outside Claude Code the hook answers with one block instead of a question. The hook deletes the snapshots of sessions that have not worked for more than one day.

**An answer for a person.** Only a person answers an approval request. The hook stops the command `harness allow` under any name of the CLI and the script that sends an answer of the Console before they run, with the code `self-approval`. File tools do not edit the request directory in the user state directory (`~/.local/state/harness/approvals`).

An edit of unprotected keys of `.harness/project.json`, a read of the files, a mention of their names in a command, and a write of the `permissions` key that the AI itself makes do not stop the work.

**apply_patch in Codex.** Codex sends a file edit as `tool_name: "apply_patch"` with the patch body in `tool_input.command`. The `apply_patch_payload.py` adapter parses the patch the same way as the runtime does (a heredoc wrapper `<<EOF`, spaces around the markers, `*** Environment ID:`, `*** End of File`, `*** Move to:`) and turns the header paths `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:` into absolute paths from the payload `cwd`. Each path gets the same decision as `Write`/`Edit`. A patch for several files is blocked if even one path is blocked. For `.harness/project.json`, the protected keys before and after are computed by the runtime's semantics: for Add, the patch content; for Delete and for Move away from the file, the file no longer exists; for Update, the applied chunks (a search for lines tolerant of spaces and typographic characters, as in the runtime). An Update whose lines are not found in the file is `hook-policy-unparseable`. A patch that the runtime itself would reject (no `*** Begin Patch`/`*** End Patch`, an empty path, an empty Update, junk after `*** End Patch`), and a `tool_input.command` that is not a string, is blocked as `apply-patch-unparseable` with a remedy: which patch format to send. A Delete or Move of `.harness/project.json` without the protected keys is allowed: the keys do not change.

**apply_patch in Bash.** The same adapter parses the shell form `[cd <directory> &&] apply_patch <<'EOF'`, and the hook checks each operation before the run like the patch above. A body of this form that does not parse gives `apply-patch-unparseable`. A patch in a command of another form is checked by its result, like any command.

Remaining limitations. What a script did is visible only after the command, and the command itself can delete the snapshot: the hook protects from a mistake of the agent, not from a malicious process with the rights of the user. When the snapshot cannot be written, there is nothing to compare, and the command passes. An edit that a human makes during the session of the agent, and a switch to a branch with other hook settings, are reported once as a change too. The hook does not protect a waivers file at another path from `quality_metrics.mutation.waivers_path`.

## 3. Contracts
- **Input (Input/Brief):** The `PreToolUse` or `PostToolUse` JSON payload through stdin: `tool_name`, `tool_input` (`command`, or `file_path`/`notebook_path` with the edit content; for `apply_patch`, the patch is in `command`), `cwd`, and, for the snapshot, `hook_event_name` and `session_id`.
- **Output (Output/Report):**
  - **Allow:** code `0` and an empty stderr.
  - **Manual confirmation:** `hook-policy-changed` before the next command in Claude Code: code `0`, the verdict `ask`, and JSON `hookSpecificOutput.permissionDecision: "ask"` in stdout. For the other AIs this is a refusal. A person lifts the refusal `mcp-config-edit` by its code, like the refusals of other hooks. Other reasons never ask.
  - **Block:** code `2`, a message with the prefix `[reason_code]` in stderr, and the verdict `block`. Codes: `agent-config-edit`, `mcp-config-edit`, `hook-policy-changed`, `hook-policy-unparseable`, `apply-patch-unparseable` (the `apply_patch` patch does not parse), `self-approval` (the agent answers a request instead of a person), `hook-policy-protected` (the edit changes `quality_metrics.mutation`, `.harness/mutation-waivers.json`, or the decision journal, or the call has no path of a file). All codes are registered in `harness/orchestration/system_fields.v1.json` (`hook.reason_code`).
## Source

[protect_hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_hook_policy.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py), [approvals.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/approvals.py)

## See also {#see-also}

- [Hook policy and profiles](../reference/hooks.md): the `hook_policy` key, the profiles, and the reason codes.
- [project.json](../getting-started/settings/project.md): how a person changes `hook_policy` and `quality_metrics.mutation`.
- [Mutation QA](../guides/mutation-qa.md): the mutation QA policy and the list of waivers.
- [Integrations](../getting-started/settings/integrations.md): how to connect the MCP servers of a project.
- [install-and-update](install-and-update.md): how to return the hook settings to the template.
- [Useful commands](../guides/commands.md): how to allow an edit of `.mcp.json` once.
