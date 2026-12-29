# Configure a project in the console

The console connects a Git repository, edits `project.json` and `orchestration.json`, checks the
result and saves configuration versions. It previews changes and asks before writing.
Field definitions belong in [Settings](getting-started/settings/index.md).

This guide describes the terminal interface. The web console works with the same data but looks
different: a floating sidebar with 13 sections on the left (the `[` key collapses it), `⌘K` or
`Ctrl+K` opens a palette to jump between sections, the tabs of a section are pills, and the theme
switches in the top bar. The terminal's keyboard shortcuts and action names do not describe the
layout of the web console.

## Connecting a project

1. Choose "Open project" (`1`) on the home screen and enter a local Git repository path.
   Run `git init` first for a new directory.
2. Choose "Check path". The console identifies `init`, `adopt` or `update`, installed capabilities
   and conflicts. Local diagnostics start automatically.
3. Review the installation plan. Changing capabilities replaces the managed capability set.
   Resolve conflicts and local edits before confirmation; this screen does not enable force.
4. Confirm the displayed installation command, then open "Configuration".
5. After configuration, review the repeated diagnostics. "Open project" makes the selected
   repository the target of the other console sections.

Cancel keeps the previous target. You cannot switch projects while a command runs.

### Diagnostics on connect

"Offline" checks local files and the environment. "Online" separately checks authentication,
repository access and GitHub/GitLab permissions; a local tracker skips network checks.
After confirmation, "Fix" applies local health repairs and repeats diagnostics.

`skipped` means a check did not run. Reading sandbox settings files does not prove actual worker
access. See the [orchestration access chapter](guides/orchestration/access.md).

### Harness features

The "Features" tab of "Diagnostics" shows 26 Harness features in eight categories: execution,
roles, hooks, context, process, publication, capabilities and platform. The console server builds
the list (the `features.snapshot` message) from the package capability catalog, the
`.claude/hooks` and `.claude/agents` files, the hook wiring in the runtime settings and the keys of
`.harness/project.json` and `.harness/orchestration.json`. A feature is "Working", "Partial",
"Not working" or "Disabled". A disabled feature is not an error.

Three features with a boolean configuration key have a switch:

| Feature | Key |
| --- | --- |
| Worker attestation | `orchestration.json` › `worker_attestation_required` |
| Project memory | `project.json` › `memory.enabled` |
| Retry and attention | `orchestration.json` › `infrastructure_retry_policy.enabled` |

The other features show a disabled switch with the reason. The server computes the state after
the switch and the requirements left unmet: it evaluates the feature again with the key flipped.
For example, memory without `memory_policy.source_types` and `memory_policy.allow_paths` becomes
"Partial" once enabled. A switch uses only the confirmed configuration write
(`configuration-apply`): the confirmation shows what stops working and the before/after plan.
"Cancel" changes nothing. When a file changed after the snapshot, the write is
refused and the version conflict text appears next to the feature.

## Updating Harness

Open "Update Harness" (`2`) and inspect the version, drift and diff of each changed file.
Choose a mode before confirming the command. The [guide](guides/update.md) describes the whole update,
including the harness clone and the runtime.

| Mode | What it changes |
| --- | --- |
| Plain `update` | Updates under normal rules and reports local conflicts |
| `--force-managed-files` | Overwrites the managed snapshot, preserving seed files |
| Selected seed files | Passes `--force-seed-file PATH` for each selected file |

"Check again" rereads changes. Review the plan again if it changes after the preview.

### Runtime adapters in settings

The install/update preview shows missing or outdated adapters.
A confirmed plain `harness update` restores them within the selected capability set.
It does not change transport or add `backend-orchestration` automatically.

## Steps and draft

1. Open "Configuration setup" (`8`) and choose one or both files.
   The wizard loads current values and uses a template for a missing file.
2. Visit the fields you need. Each step describes its purpose, current answer and recommendation
   with a reason. Enter strings without quotes; enter numbers, lists and objects as JSON.
3. For `provider_profiles`, `assignment_plans` and lists, choose menu or JSON editing.
   Both update the same draft. "Previous step" and "Next" preserve answers.
4. Choose "Review". Inspect JSON, the diff, schema checks and validator diagnostics.
   The error list links to the relevant field.
5. Choose "Apply" and confirm the target. Working files stay unchanged until this action.

If a file changes externally, writing stops. "Load external changes" merges the new version with
your draft and lists conflicting fields; your answers win in those fields.
Review the diff again before applying. Closing an unsaved draft requires confirmation.

`approval_policy=auto` requires `human_approval_gate=trusted` and `worker_attestation_required=true`.
Setting `access_policy` does not itself grant runtime access.

The clipboard uses an available system utility; without one, the application clipboard remains.
`HARNESS_CONSOLE_SYSTEM_CLIPBOARD=0` disables the system clipboard. Terminal paste is usually
available through Ctrl+Shift+V.

## Versions and recovery

"Save version" in the configuration menu saves the working configuration.
The same button on the "Review" screen saves the draft without applying it.
A snapshot includes both files, including file absence, description, date, Harness version and hashes.
It stays local in `.harness/config_versions/` and survives cleanup. It excludes the ledger and worktrees.

Before restoring, select a version, read its diff and confirm.
The console checks hashes and compatibility. Before applying or rolling back, it saves the current
files as a separate version. Restoring a snapshot that omits a file deletes that file.
A damaged or incompatible version cannot be applied.

A file lock and journal protect coherent writes of the two configuration files.
The wizard recovers an interrupted transaction; if files were edited manually afterwards,
automatic recovery stops to preserve external edits.

Do not enter secrets in commands, configuration or version descriptions. A recognized secret blocks
snapshot creation; a variable reference such as `TOKEN=$CI_TOKEN` is allowed.
Detection does not cover all secrets. Keep authentication in the standard CLI store.

## CLI hints

AI is off by default. "Check CLI" determines whether `codex`, `claude`, and `gemini` are present, support the
required flags and are authenticated, without asking a model. To make a request, select an available
CLI and choose "Ask AI". The wizard uses existing CLI authentication and does not ask for keys.

The request includes the field description, up to four choices, stack traits, OS and recommendation.
Commands, the project path and configuration values are not sent. The CLI runs in a temporary directory
while keeping its normal authentication environment. Codex uses a read-only sandbox with user settings
and tools disabled; Claude Code uses `-p --safe-mode --tools "" --strict-mcp-config`.
The session is neither saved nor continued. Requests have a 90-second limit and a response-size limit.
Moving to another step cancels the pending result.

Taking the answer into the draft is a separate action ("Use AI advice"). Checks and write confirmation remain required.
Unsupported CLI versions, network, authentication or response errors leave plain hints available.

## Settings in the web console

The web console "Settings" section (`#/configuration`) has five tabs:

- "Overview": the state of `project.json` and `orchestration.json`, the resolved policy values and
  the runtime adapters with a confirmed update.
- "Parameters": the wizard by groups. Each parameter shows the schema default, the current value and
  the console recommendation with its reason. "Accept the console recommendation" changes the draft only.
- "JSON": both files as text, one tab per file. A JSON edit and an answer on the "Parameters" tab
  change the same draft.
- "Changes": the change list of the draft, the version description and the "Save the draft as a
  version" and "Apply" buttons. Writes start only here, always after a confirmation.
- "History": the saved versions in `.harness/config_versions/` and the JSON of the selected version
  with secrets masked. A version that cannot be read shows the reason instead of an empty panel.
  Restoring a version is available in the TUI only.

AI hints on the "Parameters" tab are off by default: choose "Codex CLI", "Claude Code CLI", or
"Gemini CLI" instead of "No AI". "Check CLI" shows CLI presence, version support and authorization separately and never
calls a model. A request is sent only by the "Ask AI" button. The browser sends the server only the
file and path of the parameter; the server reads the saved files and sends the CLI the same
allowlisted facts as the TUI. An answer is bounded by 90 seconds. "Cancel", moving to another
parameter or switching the CLI cancels the request. "Accept AI advice" changes the draft only. On a
refusal, a timeout or an invalid answer, the reason and the console recommendation are shown and the
draft does not change.

## What is not checked automatically

Automated checks do not prove an external tracker, a real model request or actual worker permissions
in your environment. These scenarios need separate checks.
## Web Console and Visual Editor Updates

- **Visual editors in Settings → Parameters**:
  - `assignment_plans` renders role cards with `default_runtime` and `transport` selectors and expandable per-runtime `model`/`effort` editors;
  - other `object` settings (`extensions`, `provider_profiles`, etc.) share the uniform `ObjectJsonEditor` (key→value rows or expandable nested cards) with a `JSON` toggle;
  - array settings with `item_type` support switching between **Cards** and **Text** modes;
  - **Standards RAG** settings (`standards_rag`: `enabled`, `top_k`, `min_recall_at_5`, `max_noise_ratio`) are exposed directly in the wizard — see [Engineering Standards Library](guides/standards-library.en.md);
  - empty defaults (`default: —`) are hidden, and the **Default** button appears only when a default exists.
- **Resizable panels**: draggable dividers control JSON outline width (`treeWidth`), live JSON preview width (`liveWidth`), and AI chat height (`chatHeight`), persisted in `localStorage`.
- **Agent Activity (Antigravity)**: Antigravity is listed as a structured source in the legend (`Claude Code, Antigravity: structure`), consecutive streaming `output` chunks are coalesced into one readable message block, and duplicate tool-name prefixes (`read_file: completed`) are trimmed.
- **Task Board, spinners, and analytics**: task cards show the `assignee` login, refresh/check buttons spin via `RefreshButton`, and the Orchestration "PR per day" chart uses cached bulk tracker lookups deduplicated by `pr_url`.

Console behavior is checked against [its source](https://github.com/PVMalove/agent-harness-next/tree/master/harness/console).
