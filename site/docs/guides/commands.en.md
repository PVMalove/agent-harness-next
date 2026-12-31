# Useful commands

This page collects the commands you need every day: check the installation, start the runtime and the
console, answer a hook, look at the context, remove temporary data. The
[CLI reference](../reference/cli.md) holds the full list of commands and flags.

Run the examples from the project root: the dot at the end of a command means the current repository. If the
`harness` command is not found, [install it](../getting-started/index.md#the-harness-command) or call
`python3 harness/bin/harness.py` from the harness clone.

## Command by task {#by-task}

| What you need | Command | Changes the project |
| --- | --- | --- |
| Check the installation and the environment | [`harness health .`](#health) | no, without `--fix` |
| Start the orchestration runtime | [`harness-runtime serve --repo .`](#runtime) | only the orchestration state |
| Open the web console | [`harness console . --web`](#console) | no, until you confirm an action |
| Allow an action that a hook stopped | [`harness allow <code>`](#allow) | no |
| Check the project pipeline | [`harness flows .`](#flows) | no |
| See how much context a session start takes | [`harness context-budget .`](#context) | no |
| Find an earlier decision | [`harness memory search . "<query>"`](#context) | no |
| See what an update would change | `harness diff .` | no |
| Update harness in the project | [`harness update .`](update.md) | yes |
| Show temporary data that can be removed | [`harness cleanup .`](#cleanup) | only with `--apply` |
| Calculate the cost of an epic | [`/delivery-stats <epic>`](#delivery-stats) | no, it creates a local report |

## Check the installation: health {#health}

```bash {.ah-code-wrap}
harness health .                  # local checks, changes nothing
harness health . --online         # also tracker access: login, permissions, labels
harness health . --fix            # fix what can be fixed automatically
harness health . --json           # a report for a script
```

Run `health` after an installation or an update, after you clone the project, and whenever the agent does not
see the skills or a hook behaves oddly. The report has these groups (the command prints their names in
Russian):

| Group | What it checks |
| --- | --- |
| Harness files | The snapshot and its lock, [`project.json`](../getting-started/settings/project.md), `orchestration.json`, [`flows.json`](custom-flows.md), the skill profiles and registry, the context budget |
| Harness directories | The `.harness` directories exist or can be created, and are writable |
| Repo Map | The level of the project graph: with parsers or simplified |
| Project memory | The index and the search model |
| Project standards | The configuration, catalog and index of the [standards](standards-library.md) |
| Environment | Git, Python, `uv`, the executables for QA, the AI sandboxes, the Windows limits |
| Project hooks | The [hooks](../concepts/hooks.md) are connected and answer a probe command; `test-author` is ready |
| Task tracker | The tracker address; with `--online` also the login, access, permissions and labels |
| Orchestration | The runtime, the state of batches and dispatches, forgotten worktrees, the adapters and worker programs |

Every check ends with one of these statuses. `--json` prints them as words; the normal report uses the
markers ✅, ⚠️, ❌ and `-`:

- `ok`: everything is in order.
- `warn`: you can work, but something is not fully configured.
- `fail`: a part of harness does not work. The next line explains how to fix it, often with a ready command.
- `skipped`: the check did not run, for example without `--online` or without `backend-orchestration`. This
  does not confirm that everything is fine.

Exit code `1` means at least one `fail`, and `0` means there is none; `warn` does not change the code. So you
can use `harness health .` as a script step.

`--fix` creates missing directories, rebuilds the skill registry, the skill profiles and the standards index,
and adds a missing `test_author` block from the developer plan. Together with `--online` it creates the
missing labels in the tracker. It never touches system settings or worktrees. To apply one fix, name the
check: `harness health . --fix --check files.skill_registry`. The `--hook <name>` flag explains one hook
instead of printing the report.

If a message is unclear, look it up in [Troubleshooting](troubleshooting.md).

## Start and check the runtime {#runtime}

Only a project with `backend-orchestration` needs the runtime: the `harness-runtime serve` process keeps the
orchestration state. While it is not running, the batch, dispatch and QA commands refuse with
`runtime_unavailable`.

```bash {.ah-code-wrap}
harness-runtime serve --repo .      # runs until you stop it
harness-runtime stop --repo .
harness-runtime restart --repo .    # after you update the binary
```

Check that it answers:

```bash {.ah-code-wrap}
python3 .harness/orchestration/coordinator.py --repo . runtime status
```

The answer names the pid, the version and the protocol. Start `serve` in your own terminal, outside the agent
sandbox. In Claude Code, [autostart](orchestration/operations.md#runtime-autostart) does it; Codex and
Windows have no autostart. In a new project, a human first creates the store once with
`harness-runtime init`: the [Runtime](orchestration/setup.md#runtime) section describes that command and the
`systemd` service.

## Open the console {#console}

```bash {.ah-code-wrap}
harness console .                   # the terminal interface
harness console . --web             # the web console in a browser
harness console . --web --no-open   # only print the address
```

Both versions need `uv`, and the first start needs the network: it downloads the console dependencies. With
`--web`, the command starts the console server or finds a running one, prints the address
`http://127.0.0.1:<port>/?token=…` and exits, while the server keeps running. The token in the address opens
the console, so do not share it.

If the server does not start or `uv` is not found, the command names the reason and shows the
`harness health` report. The [Web console](../demo/index.md) page describes the sections and the controls.

## Answer a hook request: allow {#allow}

A hook stops some actions of the agent and waits for a human decision. The answer of the hook contains a
request code. Open your own terminal and run:

```bash {.ah-code-wrap}
harness allow <code>
```

The command shows the action, the directory and the reason for the stop, and asks whether to allow it once
(answer `yes` or `no`). The permission is valid for 10 minutes, once, and only for this action in the same
session and the same directory. A request waits for an answer for a day.
[One-time permission](../reference/hooks.md#allow) lists all the time limits. The agent cannot run this
command for you.

The command is not the only way to answer:

- **In a Claude Code session.** The agent repeats the action, and you answer the question in the session.
- **In the [web console](../demo/index.md), if a worker ran the action.** Its request appears among the
  pending decisions, where you allow or deny it. The worker waits up to 5 minutes for the answer and
  continues right after the permission. A request of an ordinary session does not appear in the console.

Not every refusal can be lifted. A human merges a PR, commits to a protected branch, edits hooks or sends a
secret personally. The [rule table](../reference/hooks.md#rules) shows which reasons of a refusal a human can lift,
and [How hooks work](../concepts/hooks.md) explains how hooks decide.

## Check a flow {#flows}

```bash {.ah-code-wrap}
harness flows .
harness flows . --flow builtin-backend
```

The command validates the whole `.harness/flows.json` and prints the selected flow: its stages and what
selected it, the flag or `default_flow`. On an error it lists every problem found and exits with a non-zero
code. Run it after each edit of the file. [Flow troubleshooting](flow/troubleshooting.md) explains common
errors.

## Look at the context, memory and Repo Map {#context}

```bash {.ah-code-wrap}
harness context-budget .                            # what takes up the context at the start
harness memory search . "retry rules"               # pointers to decisions and documents
harness memory build .                              # build the memory index
harness parsers status .                            # state of the Repo Map parsers
harness parsers install . --language python         # install a language parser, needs the network
```

- `context-budget` estimates the instructions, the rules and the descriptions of skills and subagents for
  Claude Code and Codex. If the budget is exceeded, cut the set with a
  [skill profile](../getting-started/settings/skill-profiles.md).
- `memory search` returns the path, status and hash of a source, not its text. The index stays empty until
  you allow sources: [Project memory](../concepts/memory.md) describes how.
- `parsers` installs the parsers without which [Repo Map](../concepts/repo-map.md) builds a simplified graph.
  Languages: `python`, `typescript`, `javascript`, `go`, `java`, `csharp`.

## Remove temporary data: cleanup {#cleanup}

```bash {.ah-code-wrap}
harness cleanup .                                   # show the plan
harness cleanup . --apply                           # delete by the plan
harness cleanup . --mode hard                       # a plan with the cache, reports and worktrees
harness cleanup . --mode hard --apply --confirm HARD
```

Without `--apply`, the command only prints the plan: what it would delete, what it keeps and why. The plan
takes data older than 24 hours; `--min-age-hours` changes the threshold. The normal mode removes run data,
drafts, logs and abandoned containers. The `hard` mode adds the cache, the reports and the clean managed
[worktrees](../concepts/worktrees.md) whose commits are already in `origin`.

If the runtime does not answer, the command cannot learn which data is in use and keeps the doubtful items.

## Update harness: update {#update}

```bash {.ah-code-wrap}
harness self-update      # update the harness clone
harness diff .           # look at the changes
harness update .         # write them into the project
harness health .         # check the result
```

Only the third command changes the project. The [update guide](update.md) describes the flags for local edits
and the work from an agent sandbox.

## Calculate the delivery cost {#delivery-stats}

When an epic is closed, call `/delivery-stats <epic number>` in an agent session. The skill counts the tokens
by model, the cache share, the code volume and, if you filled in the rates, the cost. The result is a local
HTML page, and nothing is sent anywhere. You can get the same report without an agent:

```bash {.ah-code-wrap}
python .harness/reporting/delivery_stats.py --repo . --epic <number> \
  --html .harness/.sandboxes/reports/delivery-stats/epic-<number>.html
```

## See also {#see-also}

- [CLI and configuration](../reference/cli.md): every command, flag and exit code.
- [Troubleshooting](troubleshooting.md): what the messages of the installer, hooks and runtime mean.
- [Enabling and configuring orchestration](orchestration/setup.md): the first start of the runtime and the `systemd` service.
- [Project setup in the console](../console-configuration.md): the same checks and the update through the interface.
- [Hook policy and profiles](../reference/hooks.md): what hooks stop and where the decision journal is.
- [The delivery-stats skill](../skills/delivery-stats.md): what the report consists of and how exact it is.
