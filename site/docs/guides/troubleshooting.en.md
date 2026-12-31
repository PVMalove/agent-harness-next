# Troubleshooting

This page lists the messages that the installer, the CLI, and the hooks print, with their cause and
the action to take. If a message is not in the table, the next step is
[`harness health <repo>`](../reference/cli.md): it shows what exactly is not configured and often prints the fix
command itself. Errors in `.harness/flows.json` and stops of a custom pipeline are covered separately in
[Flow diagnostics](flow/troubleshooting.md).

## Installation and update

The [update guide](update.md) describes the update order and the overwrite flags.

| Message (fragment) | Cause | What to do |
| --- | --- | --- |
| `harness requires Python 3.12+` | The Python version is below the supported one | Update Python: the CLI and the installer do not run on older versions |
| `python: The term 'python' is not recognized` in PowerShell | `python` or `py` is not in `PATH` | Check the `Path` variable, open a new terminal window, or call the interpreter by its full path |
| `not a Git repository: <path>` | `init`, `adopt`, or `update` was run on a directory without Git | Run `git init` in the target directory and repeat |
| `project harness already exists; use 'harness update <repo>'` | `init` where the snapshot is already installed | Run `harness update` |
| `project harness is missing; use 'harness init <repo>'` | `update` where there is no snapshot | Run `harness init` |
| `selected skill names already exist; inspect them or use --replace-conflicts` | The project already has skills with the same names | Look at the list of conflicts; if the replacement is expected, repeat with `--replace-conflicts` |
| `update aborted due to local skill changes (drift).` | Managed files have local edits | Study the differences: to replace the snapshot use `--force-managed-files`, for the snapshot and seed files use `--force` |
| `discovery path already exists and is not managed: <path>` | Something foreign sits where the skills directory should be | For `init`, remove it manually or use `adopt`; for `adopt`, use `--replace-conflicts`; for `update`, use `--force` or `--force-managed-files` |
| `install-global.py`: `[CONFLICT] ... (re-run with --replace-conflicts ...)` | The profile or symlink location is occupied | Repeat with `--replace-conflicts`: the conflicting files are first copied to a backup |
| `install-global.py`: `Failed to create symlink` | No permission to create a directory symlink | Enable developer mode in the system or start the terminal with elevated rights |

## Project configuration

| Message (fragment) | Cause | What to do |
| --- | --- | --- |
| `.harness/project.json has unknown field(s): <name>` | A field outside the strict schema contract | Remove the field, or implement it at once in the schema, the template, and the validator; doing it separately is a divergence |
| `.harness/project.json tracker has unknown field(s): <name>` | A field inside `tracker` outside the contract | Only `type`, `host`, and `project` are allowed in `tracker` |

The allowed top-level fields are: `$schema`, `language`, `base_branch`, `branch_pattern`, `qa_gate_commands`, `pr_checklist`, `shell`,
`tracker`, `ci_required_checks`, `test_paths`, `test_runner`, `test_author`, `hook_policy`, `story_points`,
`memory`, `memory_policy`, `release`, `standards_rag`, `quality_metrics`.
The [project.json](../getting-started/settings/project.md) reference describes each of them.

Certificates, proxies, and [credentials](../getting-started/settings/secrets.md) are not written to the configuration: they stay in the personal
configuration of the tracker CLI.

## Hooks and orchestration

If a hook stopped an action you need and its message contains a request code, a human can allow that action
once. Where to answer depends on the session:

- **An ordinary session.** Run [`harness allow <code>`](commands.md#allow) in your own terminal, then the agent
  repeats the action. The permission lasts 10 minutes. Claude Code can also ask right in the session.
- **An orchestration worker.** The request appears in the [web console](../demo/index.md) among the pending
  decisions: allow or deny it there. The worker waits for the answer for up to 5 minutes. The
  `harness allow <code>` command works too.

An agent cannot answer the request for you.

| Message (fragment) | Cause | What to do |
| --- | --- | --- |
| `Zero Direct Commits: push с целевым рефом '<ref>' запрещён` | The command updates a protected branch | Work in an issue branch and push it; a human updates protected branches through a merge |
| `Zero Direct Commits: push с '<flag>' может обновить защищённую ветку` | `--all`, `--mirror`, or a pattern in the refspec updates many branches at once | Name one target branch in the command |
| `Zero Direct Commits: git не ответил, ветку коммита или push проверить нельзя` | The hook could not find out the current branch: git did not answer or the directory of the command is unknown | Repeat `git commit` or `git push` as a separate simple command from the task directory |
| `правка меняет ключ hook_policy в .harness/project.json`, or the same for `quality_metrics.mutation` | An agent tries to change the [hooks policy](../reference/hooks.md) or the mutation QA policy | A human changes the policy; the agent may edit the file without changing these keys |
| `настройки ИИ, Git и каталоги hooks агент не правит: <path>` | An attempt to write to the settings of an AI client, Git, or the hooks directories | A human changes these files: their content determines what is blocked at all |
| `this repository is in the file-ledger epoch` | The project has not been moved to the runtime store yet, and the command needs the new epoch | Run `harness-runtime migrate` once as the [upgrade guide](upgrade-2-0.md) describes and repeat the command |
| `this repository has no orchestration state, and the coordinator does not create a file ledger` | The new project has no runtime store yet | Run `harness-runtime init` once with a human approval, as the [upgrade guide](upgrade-2-0.md) describes, start `serve`, and repeat the command |
| `[internal-error] hooks: guard.py завершился с кодом …` or `Python 3.9+ не найден` on every action | The hook core is damaged, or `PATH` has no Python 3.9+ | A human runs `harness update <repo>` in a terminal: the command restores missing files. `--force-seed-file <path>` replaces a changed file and keeps its previous bytes in `.harness/.sandboxes/seed-backups/`. Then restart the AI session |
| `hooks отвечают неверно: <AI> (…)` in `harness health` | The settings are in place, but the hook did not stop a dangerous command or stopped an ordinary one | A human runs `harness update <repo>` in a terminal and restarts the AI session |
| `ещё ни разу не запускались: <AI>` in `harness health` | The journal has no decision for this AI: nobody used it in the project, or it does not trust the project folder | If you work in it, [confirm the trust](../runtime-discovery.md) and start a new session |
| `ledger validate` finds a divergence in the audit chain | The state was edited around the CLI, or the chain is damaged | Do not edit `.harness/orchestration/state/` manually; read the report and choose a [recovery route](orchestration/recovery.md) |

The recovery commands (`ledger lock-status`, `qa clear-stale-lease`, `batch rewind`, `dispatch cancel`,
`ledger release-lock --force`) are not blocked by any hooks profile: otherwise there would be no way
out of a refusal. `ledger release-lock --force` still requires human approval.

## health as the first step

`harness health <repo>` without flags changes nothing and shows checks of files, directories, the
environment, and the project graph.

- `--fix` creates the missing `.harness/` directories, rebuilds a stale skills registry, the
  [skill profile](../getting-started/settings/skill-profiles.md) directories, and the standards index, and adds
  the test-author block to the hook settings. It does not change system settings or worktrees.
- `--online` adds tracker checks: CLI authorization, remote availability, permissions, and labels. Together with
  `--fix` it creates the missing labels.
- `--json` prints a machine-readable report for scripts.

Each line is marked `ok`, `warn`, `fail`, or `skipped`; on `fail` the command prints the cause and
the fix command. The "Orchestration" group appears only when `backend-orchestration` is installed.

<span id="next"></span>

## See also {#see-also}

- [Useful commands](commands.md): checks, recovery and cleanup in one command each.
- [CLI and configuration](../reference/cli.md): the flags of `health` and `update` and the exit codes.
- [Map of hooks](../hooks/index.md): a page for each hook with its refusal text and reason.
- [Diagnostics and state](orchestration/operations.md): checks of the runtime, the store and stuck dispatches.
- [Recovery](orchestration/recovery.md): what to do with a stopped batch.
- [FMEA catalog](../concepts/fmea.md): which errors the agent fixes by itself.
