# Quick start

Agent Harness Next installs skills, hooks, and context documents into a project as a verifiable
snapshot. After installation the project does not depend on the harness repository. Skills and hooks work through the native
mechanisms of Claude Code, Codex, and Gemini CLI, and orchestration uses the Rust runtime and the local runtime store.

!!! note "Early access"

    This site describes the current version, but behavior and flags still change. Before you install
    into a working project, make a backup and check the requirements.

## Start with an agent {#agent-setup}

[New project](../skills/start-project.md) · [Existing project](../skills/integrate-project.md) · [Shape the idea](../skills/grilling.md) · [Terms and ADRs](../skills/vendor/domain-modeling.md).

??? quote ah-skill-text "Agent prompt: start a new project"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Read and invoke the installed start-project skill; do not duplicate or bypass its phases.
    If it cannot be located, report the missing skill instead of simulating it.
    Start with the idea: goal, users, recurring work, project type and stack constraints.
    Follow Shape to decide whether to stay in conversation, write a brief, seed a repository or
    assemble a harness. Ask before creating a repository; do not assume software or choose a stack.
    For an approved seed, agree on structure, CONTEXT.md terminology and first ADRs for stack,
    branching and QA. Record only confirmed decisions with sources; leave open choices explicit.
    For approved harness assembly, choose capability, language, branch pattern, actual QA commands
    and project.json from evidence and answers. Keep phases independently reviewable.

    --8<-- "agent-prompt.txt:finish"
    ```

??? quote ah-skill-text "Agent prompt: integrate an existing project"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Read and invoke the installed integrate-project skill; do not duplicate its workflow.
    If unavailable, report the missing skill instead of pretending to invoke it.
    Audit read-only first: manifests, actual build/test commands, CI, branches, domain, existing
    AI instructions/configuration, ADR conventions and installed harness state. Preserve live work.
    Present findings, conflicts and the proposed installation manifest; wait for confirmation.
    Offer optional decision-history reconstruction separately when useful. Read that skill's
    RECONSTRUCT-HISTORY.md only for the approved investigation; do not invent reasons from code.
    Each proposed ADR needs evidence/source links; label uncertainty and obtain consent before
    writing inferred decisions. Create or extend the existing ADR convention and CONTEXT.md.
    Only after the approved audit/manifest, install the selected capability without replacing
    unrelated native settings. Configure project.json with discovered QA commands, not guesses.

    --8<-- "agent-prompt.txt:finish"
    ```

## Installation path

Select a build. The diagram shows which snapshot ends up in the project. The nodes are clickable.

<div class="ah-flow" id="ah-install-flow">
  <div class="ah-core-scroll"><div class="ah-core is-fit" id="ah-install-map"></div></div>
  <div class="ah-flow-note" id="ah-install-note" aria-live="polite">
    <b>Select a build</b>
    <span>Click a capability or any node of the diagram.</span>
  </div>
</div>

## Requirements

| Component | Requirement |
| --- | --- |
| Python | 3.12 or newer |
| Git | The project directory is already initialized as a Git repository |
| Runtime | Claude Code, Codex, or Gemini CLI: skills and hooks connect natively. Hooks also exist for Antigravity and Grok Build; [skill discovery](../runtime-discovery.md) lists the clients |
| OS | Linux; on Windows, a supported runtime and a named pipe |
| `uv` | Required for the console environment and local harness checks; absence produces `environment.uv: fail` |
| `harness-runtime` | For backend orchestration; building from source requires Rust 1.100.1+ |
| Optional | Docker or rootless Podman for the [container worker and QA](settings/container.md) |

Harness does not install the project's own dependencies. Prepare them separately using the
[environment guide](settings/environment.md).

## 1. Install the global layer

The global layer is installed once per machine. It holds a minimal instruction profile and the
`start-project` and `integrate-project` skills. The `--runtime` option is repeatable. Besides the clients in the
example, it accepts `antigravity`, `kimi`, `opencode`, and `hermes`.

```bash {.ah-code-wrap}
python3 bin/install-global.py --target-home "$HOME" \
  --runtime claude --runtime codex --runtime gemini
```

`--check` shows the status without writing. `--replace-conflicts` replaces conflicting files and
saves a backup of them first. The installer does not touch MCP, models, plugins, credentials, or
permissions.

### The `harness` command

`--cli` installs a `harness` command into `~/.local/bin` (`harness.cmd` on Windows). That directory
must be on `PATH`; the installer reminds you when it is not. The command runs
`harness/bin/harness.py` of the clone the installer ran from. Keep a separate clone for this that
nobody develops in, for example `~/.local/share/agent-harness`. Then switching branches in your
development clone does not change the code that updates your projects.

```bash {.ah-code-wrap}
python3 ~/.local/share/agent-harness/bin/install-global.py --target-home "$HOME" --cli
```

The [update guide](../guides/update.md) describes how to update the clone and the projects later and
what to allow in the agent sandbox.

??? quote ah-skill-text "Agent prompt: global layer"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Locate bin/install-global.py in the actual harness source and inspect --help.
    Inspect --check before proposing installation. Ask which runtime(s) and target home are needed;
    --runtime is repeatable. Show the exact command and global-file effects, then obtain approval.
    After approval run that installation and check status again. Do not replace conflicts without
    separate approval; explain the documented backup behavior. Do not configure credentials/MCP.

    --8<-- "agent-prompt.txt:finish"
    ```


## 2. Connect the harness to a project

Start a new project with the `start-project` skill. Start an existing project with
`integrate-project`: it studies the repository conventions first and then embeds the harness.

Direct installation into a Git repository:

```bash {.ah-code-wrap}
python3 harness/bin/harness.py init /path/to/repository \
  --capability engineering-suite \
  --project-type software --stack python --base-branch main --language ru \
  --qa-gate-command "make test"
```

If the project already has its own skills, use `adopt`. It keeps everything that is not part of the
selected capability. If a skill name from the capability is already taken, `adopt` fails and prints
the list of conflicts. `--replace-conflicts`
replaces the conflicting directories without a backup, so check the list first.

```bash {.ah-code-wrap}
python3 harness/bin/harness.py adopt /path/to/repository \
  --capability engineering-suite --replace-conflicts
```

A capability sets the snapshot contents. Choose one build.

| Capability | What it adds |
| --- | --- |
| `project-foundation` | The default domain-neutral base: design, research, handoff, and the project language. |
| `mattpocock-suite` | The full upstream set, pinned to a verified commit. |
| `engineering-suite` | On top of `mattpocock-suite`: the engineering workflow, epics and tickets, triage, two-axis review, `qa-gate`, and PR preparation. |
| `backend-orchestration` | On top of `engineering-suite`: a coordinator, roles, briefs, worktrees, a ledger, and a QA lane. |

<span id="standards"></span>You can add [engineering standards](../guides/standards-library.md) to a build by repeating `--capability`. A build is complete without
them.

| Add-on | What it adds |
| --- | --- |
| `standards-core` | The `standards` skill, architecture and common technology rules, and templates. |
| `standards-python` | On top of `standards-core`: Python rules. |
| `standards-csharp` | On top of `standards-core`: C# rules. |

??? quote ah-skill-text "Agent prompt: connect the harness"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Determine whether the repository is new, established or already harnessed. Recommend the
    installed start-project, integrate-project or an explicit CLI installation based on that state.
    Inspect harness --help; ask unresolved capability, project type, stack, base branch, language
    and QA commands. Show install/adopt effects and conflicts. Execute only the approved command;
    do not silently use --replace-conflicts or overwrite project configuration.

    --8<-- "agent-prompt.txt:finish"
    ```


## 3. Check the installation: health

`health` checks the installation and the environment, and without flags it changes nothing. Run it
after `init`, `adopt`, or `update`, after you clone a project, and when the agent does not find the skills.

```bash {.ah-code-wrap}
python3 harness/bin/harness.py health /path/to/repository
python3 harness/bin/harness.py health /path/to/repository --fix
python3 harness/bin/harness.py health /path/to/repository --online
python3 harness/bin/harness.py health /path/to/repository --json
```

| Flag | What it does |
| --- | --- |
| no flags | Local checks of files, directories, the environment, and the Repo Map. |
| `--fix` | Creates the missing `.harness/` directories, regenerates a stale skill registry, the skill profile directories, and the standards index, and adds the test-author block to the hook settings. It does not touch system settings or worktrees. |
| `--online` | Adds tracker checks: `gh`/`glab` authorization, origin reachability, permissions, and labels. Without the flag, only the local `tracker.project` check runs; the other `tracker.*` checks are skipped. Together with `--fix` it creates the missing labels. |
| `--json` | Prints a machine-readable report with `schema_version: 1`. |

Each line is marked `✅` ok, `⚠️` warn, `❌` fail, or `-` skipped. On `fail` the command prints the
reason and the command that fixes it. The "Orchestration" group appears only with `backend-orchestration`.
It shows the runtime, the ledger, unfinished batches, dispatches without activity, and untracked worktrees.

??? quote ah-skill-text "Agent prompt: check health"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Run the installed local harness health for the exact repository; this does not require online
    checks. Explain ok/warn/fail/skipped and their concrete consequences, without copying secrets.
    Propose fixes one group at a time. Ask before --fix, inspect its effects, then run only approved
    repairs and recheck. Do not use --online without consent; tracker login and permission changes
    remain the user's actions. A skipped check is not a passed check.

    --8<-- "agent-prompt.txt:finish"
    ```


## 4. First task {#4-first-commands}

Work goes ticket by ticket. Before the first ticket, invoke [`/setup-labels`](../skills/setup-labels.md)
in the agent once: the skill creates the labels in the tracker. Then pass the ticket to
[`/triage`](../skills/triage.md) to clarify the requirements and set the labels. They define the route:

| Ticket labels | Command | How the work goes |
| --- | --- | --- |
| `afk`, `pipeline::fast` | [`/fast-implement`](../guides/fast-implement.md) | The agent completes a small task in one pass in the current session. |
| `afk`, `pipeline::full` | [`/implement`](../guides/implement.md) | Roles pass the gates from the plan to QA. Requires `backend-orchestration`. |
| `hitl` | [`/to-guide`](../skills/to-guide.md) | The agent prepares a guide, and a person writes the code. |

When the branch is ready, invoke [`/to-pull-requests`](../skills/to-pull-requests.md): the PR opens after your confirmation, and you
perform the merge. The [workflow guide](../guides/workflow.md) describes the path from an idea to a PR.

These commands show the state of the installation:

```bash {.ah-code-wrap}
python3 harness/bin/harness.py list /path/to/repository     # installed skills
python3 harness/bin/harness.py diff /path/to/repository     # differences from the harness version
python3 harness/bin/harness.py console /path/to/repository  # tasks and reports, beta, needs uv
```

The [Useful commands](../guides/commands.md) page collects everyday commands, and the
[CLI reference](../reference/cli.md) has the full list.

??? quote ah-skill-text "Agent prompt: first commands"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Explain list and diff from the installed CLI and use them to show current state.
    Ask which next operation is wanted: update, cleanup preview or console. Preview update changes
    and cleanup's deletion set; update and cleanup --apply need explicit confirmation.
    Explain console first-run uv downloads and that its bootstrap URL contains a credential;
    do not print that URL in reports. Do not start services or perform cleanup just to demonstrate.

    --8<-- "agent-prompt.txt:finish"
    ```


## 5. Runtime {#runtime}

This section applies when `backend-orchestration` is installed: a separate `harness-runtime serve`
process keeps its state. The [orchestration guide](../guides/orchestration/setup.md#runtime) describes how
to create the store, start the runtime and set up a `systemd` service.

## 6. Everyday work {#daily-work}

Once the first task is done, these pages describe the individual processes:

- [Fixing a bug](../guides/fix-bug.md){#fix-bug}: the `/fix-bug` command first proves the cause with a
  red test, then changes the code.
- [A custom pipeline](../guides/custom-flows.md): how to add a role, a skill, or a stage to the standard order.
- [Mutation QA](../guides/mutation-qa.md): a check that the tests notice faults in the code.
- [Releasing](../guides/release.md){#release}: changelog fragments, the `/release` command and
  publication. The [`release` object](settings/project.md#release) sets the version files.
- [FMEA](../concepts/fmea.md){#fmea-rca} and [stop with RCA](../concepts/error-stops.md): what the agent
  recovers by itself and when it calls a human.

<span id="next"></span>

## See also {#see-also}

- [How Harness works](../harness-guide.md): what exactly you installed and how the parts relate.
- [Workflow](../guides/workflow.md): the path of a task from an idea to the merge.
- [Project settings](settings/index.md): which files to configure after installation.
- [Updating](../guides/update.md): how to move to a new version and keep your edits.
- [Web console](../demo/index.md): tasks, orchestration and reports in the browser.
- [Troubleshooting](../guides/troubleshooting.md): installation error messages and what to do with them.
