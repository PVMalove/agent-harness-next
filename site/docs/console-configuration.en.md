# Configure a project in the console

In the console you connect a Git repository, edit [`project.json`](getting-started/settings/project.md) and
[`orchestration.json`](getting-started/settings/orchestration/index.md), check the result and save a configuration
version. Before writing, the console shows the changes and asks for confirmation.

The console has two interfaces over the same data:

| Interface | Start | Where it is described |
| --- | --- | --- |
| Terminal (TUI) | `harness console .` | All sections of this page except the ones marked as web console |
| Web console | `harness console . --web` | [Settings in the web console](#web-settings); the menu and the other screens are on the [Web console](demo/index.md) page |

The digits in brackets below are keys of the terminal interface. They do not work in the web console.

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
access. See the [access guide](guides/orchestration/access.md).

### Harness features

The "Features" tab exists only in the web console, in the "Diagnostics" section. It shows 30 Harness features in eight categories: execution,
roles, hooks, context, process, publication, capabilities and platform. The console
determines the state from the installed capabilities, [hooks](concepts/hooks.md) and agents, the hook wiring in the
runtime settings and the keys of `project.json` and `orchestration.json`. A feature is "Working", "Partial",
"Not working" or "Disabled". A disabled feature is not an error.

Three features with a boolean configuration key have a switch:

| Feature | Key |
| --- | --- |
| Worker attestation | `orchestration.json` › `worker_attestation_required` |
| [Project memory](concepts/memory.md) | `project.json` › `memory.enabled` |
| Retry and attention | `orchestration.json` › `infrastructure_retry_policy.enabled` |

The other features show a disabled switch with the reason. Before a switch, the console evaluates the
feature again with the new key value and shows which requirements remain unmet.
For example, memory without `memory_policy.source_types` and `memory_policy.allow_paths` becomes
"Partial" once enabled. The console writes the key only after a confirmation: the dialog shows
what stops working and the before/after plan. "Cancel" changes nothing. If the file changed while the
dialog was open, the console refuses the write and shows the conflict next to the feature.

## Updating Harness

Open "Update Harness" (`2`) and inspect the version, drift and diff of each changed file.
Choose a mode before confirming the command. The [update guide](guides/update.md) describes
the whole procedure, including the harness clone and the runtime.

| Mode | What it changes |
| --- | --- |
| Plain `update` | Updates under normal rules and reports local conflicts |
| `--force-managed-files` | Overwrites the managed snapshot, preserving seed files |
| Selected seed files | Passes `--force-seed-file PATH` for each selected file |

"Check again" rereads changes. Review the plan again if it changes after the preview.

### Runtime adapters in settings

The install/update preview shows missing or outdated adapters.
A confirmed plain `harness update` restores them within the selected capability set.
It does not change transport or add the `backend-orchestration` capability automatically.

## Steps and draft

1. Open "Configuration setup" (`8`) and choose `project.json`, `orchestration.json` or "Both files".
   The wizard loads current values and uses a template for a missing file.
2. Visit the fields you need. Each step describes its purpose, current answer and recommendation
   with a reason. Enter strings without quotes; enter numbers, lists and objects as JSON.
3. For `provider_profiles`, `assignment_plans` and lists, choose menu or JSON editing.
   Both update the same draft. "Previous step" and "Next" preserve answers.
4. Choose "Review". Inspect JSON, the diff, schema checks and validator diagnostics.
   The error list links to the relevant field.
5. Choose "Apply" and confirm the target. Working files stay unchanged until this action.

The [`standards.json`](guides/standards-library.md) file has its own screen in the same menu, while the `standards_rag`
parameters of the standards search are in `project.json` and are available in the wizard itself.

If a file changes externally, writing stops. "Load external changes" merges the new version with
your draft and lists conflicting fields; your answers win in those fields.
Review the diff again before applying. Closing an unsaved draft requires confirmation.

`approval_policy=auto` requires `human_approval_gate=trusted` and `worker_attestation_required=true`.
Setting `access_policy` does not itself grant runtime access.

The clipboard uses an available system utility; without one, the application clipboard remains.
`HARNESS_CONSOLE_SYSTEM_CLIPBOARD=0` disables the system clipboard. Terminal paste is usually
available through Ctrl+Shift+V.

<span id="versions-and-recovery"></span>

## Versions and recovery {#versions}

"Save version" in the configuration menu saves the working configuration.
The same button on the "Review" screen saves the draft without applying it.
A snapshot includes both files, including file absence, description, date, Harness version and hashes.
It stays local in `.harness/config_versions/` and survives cleanup. It excludes the runtime store and [worktrees](concepts/worktrees.md).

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

## CLI hints {#cli-hints}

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

<span id="settings-in-the-web-console"></span>

## Settings in the web console {#web-settings}

The "Settings" section of the web console has six tabs:

| Tab | What it holds |
| --- | --- |
| "Overview" | The state of the files and the store, the effective values of the key policies and the section's commands |
| "Adapters" | The runtime adapters: whether they match the harness version, the plan and the confirmed update |
| "Parameters" | The parameter tree, the fields with explanations, the JSON preview and the AI chat |
| "Skill profiles" | Which [skills each role sees](getting-started/settings/skill-profiles.md) |
| "Standards" | The form and the JSON of `.harness/standards.json` |
| "Diff and versions" | The changes of the draft, the JSON of the files, the saved versions |

### Change a parameter {#web-parameters}

1. On the "Parameters" tab, select a parameter in the tree. The console shows its type, the value in the file, the
   default and its own recommendation with the reason.
2. Change the value or press "Use recommendation". Only the draft changes. Objects and lists are edited as cards or
   as text. You can drag the borders between the tree, the JSON preview and the AI chat.
3. Open "Diff and versions" and check the changes. You can also edit the whole JSON here: the tabs share one draft.
4. Press "Apply…" and confirm the write. The "To a version" button saves the draft as a version and does not change
   the working files.

"Save the current one" creates a version from the working configuration. The console shows saved versions with secrets
masked. You can restore a version only in the [terminal interface](#versions).

### Ask AI {#web-advisor}

The AI chat is on the "Parameters" tab and works through the Codex, Claude or Gemini CLI with your authentication.
Until you press a button, no request goes to a model.

1. Choose a CLI and press "Check CLI". The console shows separately whether the CLI is found, its version is supported
   and it is authenticated. This does not call a model.
2. Press "Suggest for …" to get a value, or "Risks and trade-offs" to learn the consequences.
3. Press "To the draft" if the value fits. Writing the file remains a separate step.

The CLI receives the same facts as from the [terminal interface](#cli-hints). An answer is limited to 90 seconds. The
"Cancel" button, moving to another parameter or switching the CLI cancels the request. On a refusal, a timeout or an
unsuitable answer, the console shows the reason and its own recommendation.

<span id="web-console-and-visual-editor-updates"></span>

## Working with tasks in the web console {#work}

Besides configuration, the web console shows the progress of the work:

- **Task board** shows the tickets of a spec in five columns. The console changes a ticket status after a
  confirmation, with the same `harness ticket-status` command as the CLI.
- **Orchestration** shows the stages of a batch, including bugfix and hotfix batches. The "Logs" tab shows console and
  runtime events with filters by level, source and batch, and the Saga tree.
- **Review benchmark** shows the [runs of the reviewer benchmark](guides/review-benchmark.md), their comparison and the
  adjudication. The section works only in the harness repository itself.

A running worker can wait for your answer in two cases: the runtime itself asked for access, or a hook stopped an
action. Both requests appear among the pending decisions, in the "Agent activity" section and on the "Decisions and
recovery" tab of the "Orchestration" section. There you allow the action once or deny it. The hook waits for an answer
for up to 5 minutes.

Actions of an ordinary AI session are not among these decisions. To allow such an action, run
[`harness allow <code>`](guides/commands.md) in your own terminal; Claude Code can also ask in the session itself. The
[rule table](reference/hooks.md#rules) shows which stops a person can lift at all.

## What is not checked automatically

Automated checks do not prove an external tracker, a real model request or actual worker permissions
in your environment. Check them separately.

The description is checked against [the console source](https://github.com/PVMalove/agent-harness-next/tree/master/harness/console).

## See also {#see-also}

- [Web console](demo/index.md): the demo and a description of every menu section.
- [Project settings](getting-started/settings/index.md): which files configure the harness and what is required in them.
- [Updating](guides/update.md): how to update the harness, the runtime and the project from the CLI.
- [Decisions and retries](guides/orchestration/decisions.md): which batch decisions wait for your answer.
- [Troubleshooting](guides/troubleshooting.md): what to do when a check or a hook stops the work.
