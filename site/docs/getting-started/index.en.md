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
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

    Read and invoke the installed start-project skill; do not duplicate or bypass its phases.
    If it cannot be located, report the missing skill instead of simulating it.
    Start with the idea: goal, users, recurring work, project type and stack constraints.
    Follow Shape to decide whether to stay in conversation, write a brief, seed a repository or
    assemble a harness. Ask before creating a repository; do not assume software or choose a stack.
    For an approved seed, agree on structure, CONTEXT.md terminology and first ADRs for stack,
    branching and QA. Record only confirmed decisions with sources; leave open choices explicit.
    For approved harness assembly, choose capability, language, branch pattern, actual QA commands
    and project.json from evidence and answers. Keep phases independently reviewable.

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
    ```

??? quote ah-skill-text "Agent prompt: integrate an existing project"

    ```text
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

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

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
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
| Runtime | Claude Code, Codex, or Gemini CLI: skills and hooks connect natively |
| OS | Linux; on Windows, a supported runtime and a named pipe |
| `uv` | Required for the console environment and local harness checks; absence produces `environment.uv: fail` |
| `harness-runtime` | For backend orchestration; building from source requires Rust 1.100.1+ |
| Optional | Docker or rootless Podman for the container worker and QA |

Harness does not install the project's own dependencies. Prepare them separately using the
[environment guide](settings/environment.md).

## 1. Install the global layer

The global layer is installed once per machine. It holds a minimal instruction profile and the
`start-project` and `integrate-project` skills. The `--runtime` option is repeatable.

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
harness self-update                  # the branch of origin/HEAD
harness self-update --ref <branch>   # another origin branch
harness update /path/to/repository
```

`harness self-update` fetches the branch from `origin` and detaches the clone at its latest commit.
The command refuses and leaves the clone unchanged when the clone has uncommitted changes or
commits that are not on `origin`, when `origin` has no such branch, or when the CLI lies inside
another repository.

The agent sandbox does not allow writes to `.claude/hooks`, `.claude/settings*.json` or the skills
directory, so `harness update` run by an agent fails with `Read-only file system`. An exemption by
command name does not depend on the clone path. Add to `sandbox.excludedCommands` in
`~/.claude/settings.json`:

```json
["harness update *", "harness health *", "harness self-update *"]
```

An excluded command still goes through the runtime permission check. A write into `.claude/` may
ask for confirmation. On a project with a version-3 `ledger.json`, `harness update` with the approval flags
runs migrate: only a human runs that command ([upgrade to 2.0](../guides/upgrade-2-0.md)).

??? quote ah-skill-text "Agent prompt: global layer"

    ```text
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

    Locate bin/install-global.py in the actual harness source and inspect --help.
    Inspect --check before proposing installation. Ask which runtime(s) and target home are needed;
    --runtime is repeatable. Show the exact command and global-file effects, then obtain approval.
    After approval run that installation and check status again. Do not replace conflicts without
    separate approval; explain the documented backup behavior. Do not configure credentials/MCP.

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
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

??? quote ah-skill-text "Agent prompt: connect the harness"

    ```text
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

    Determine whether the repository is new, established or already harnessed. Recommend the
    installed start-project, integrate-project or an explicit CLI installation based on that state.
    Inspect harness --help; ask unresolved capability, project type, stack, base branch, language
    and QA commands. Show install/adopt effects and conflicts. Execute only the approved command;
    do not silently use --replace-conflicts or overwrite project configuration.

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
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
| `--fix` | Creates the missing `.harness/` directories and regenerates a stale skill registry. It does not touch system settings or worktrees. |
| `--online` | Adds tracker checks: `gh`/`glab` authorization, origin reachability, permissions, and labels. Without the flag, only the local `tracker.project` check runs; the other `tracker.*` checks are skipped. |
| `--json` | Prints a machine-readable report with `schema_version: 1`. |

Each line is marked `✅` ok, `⚠️` warn, `❌` fail, or `-` skipped. On `fail` the command prints the
reason and the command that fixes it. The "Orchestration" group appears only with `backend-orchestration`.
It shows the runtime, the ledger, unfinished batches, dispatches without activity, and untracked worktrees.

??? quote ah-skill-text "Agent prompt: check health"

    ```text
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

    Run the installed local harness health for the exact repository; this does not require online
    checks. Explain ok/warn/fail/skipped and their concrete consequences, without copying secrets.
    Propose fixes one group at a time. Ask before --fix, inspect its effects, then run only approved
    repairs and recheck. Do not use --online without consent; tracker login and permission changes
    remain the user's actions. A skipped check is not a passed check.

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
    ```


## 4. First commands

```bash {.ah-code-wrap}
python3 harness/bin/harness.py list /path/to/repository
python3 harness/bin/harness.py diff /path/to/repository
python3 harness/bin/harness.py update /path/to/repository
```

| Command | Purpose |
| --- | --- |
| `list <repo>` | Lists the installed skills. |
| `diff <repo>` | Shows the differences from the snapshot pinned in the lock file; `--json` gives a machine-readable report. |
| `update <repo>` | Updates the managed files to the current harness version. If you edited the standard skills, it aborts and does not touch the files; `--force-managed-files` replaces your edits. |
| `console <repo>` | Opens the TUI panel or the web console: tasks, orchestration, reports, and recovery. |
| `cleanup <repo>` | A cleanup plan for `.harness/.sandboxes`; `--apply` deletes, and `--mode hard` requires `--apply --confirm HARD`. |
| `uninstall <repo>` | Prints the harness removal plan; `--apply --confirm UNINSTALL` removes the whole harness and saves the changed files in `.harness-uninstall-backup/`. |

`console` is beta. It needs `uv`, and on the first run it downloads dependencies, so it needs network
access. `console --web` starts the Console Server, prints a URL with a token, and opens the browser.

If `backend-orchestration` is installed, add a state check:

```bash {.ah-code-wrap}
python3 .harness/orchestration/coordinator.py --repo . dispatch preflight \
  --batch '<batch-id>' --role developer
python3 .harness/orchestration/coordinator.py --repo . ledger validate --full
```

??? quote ah-skill-text "Agent prompt: first commands"

    ```text
    Follow repository instructions. Read current files before asking: project instructions,
    .harness/project.json, .harness/orchestration.json and installed schema/examples if present.
    Inspect git status and available read-only harness health diagnostics; distinguish missing,
    skipped and failed checks. Do not assume a new directory already has a harness installed.
    Keep questions, choices and user-facing summaries in Russian. Ask only unresolved questions,
    one at a time. Offer 2-4 concrete choices plus «Другое», one consequence per choice.
    Put an evidence-based recommendation first and mark it «Рекомендуется»; do not invent facts.
    Never request, read, print or store credential values or authentication-file contents.

    Explain list and diff from the installed CLI and use them to show current state.
    Ask which next operation is wanted: update, cleanup preview or console. Preview update changes
    and cleanup's deletion set; update and cleanup --apply need explicit confirmation.
    Explain console first-run uv downloads and that its bootstrap URL contains a credential;
    do not print that URL in reports. Do not start services or perform cleanup just to demonstrate.

    Before any durable change, show the exact proposed diff or command and its effects, then wait
    for approval of that phase. Edit configuration with Edit/Write and preserve unrelated settings.
    After approved changes, run harness health and, if orchestration is installed, config validate
    --canonical --json. Summarize results and unverified behavior. Do not create commits/PRs, change
    credentials/trust, migrate state or send workers without separate explicit authorization.
    ```


## 5. Runtime {#runtime}

This section applies when `backend-orchestration` is installed. The runtime store holds the
orchestration state, and only the `harness-runtime serve` process can write it. A new project gets
its store with one command, which a human runs with their own approval:

```bash {.ah-code-wrap}
harness-runtime init --repo /path/to/repository \
  --approved-by <human> --approved-at <RFC 3339 time> --reason <text>
```

A project with a 1.x ledger needs a one-time `harness-runtime migrate` instead, also approved by a
human; the [upgrade guide](../guides/upgrade-2-0.md) describes the procedure.

After `init` or the migration, `serve` must keep running while you use orchestration. Start it
outside the agent sandbox:

```bash {.ah-code-wrap}
harness-runtime serve --repo /path/to/repository
python3 .harness/orchestration/coordinator.py --repo . runtime status
```

`runtime status` prints the pid, the version, and the protocol of the running runtime. Without the
runtime, these commands refuse:

- the `coordinator.py` commands `batch`, `dispatch`, `qa`, and `recovery`: exit code 2 and
  `[runtime_unavailable]`;
- `harness cleanup`: worktrees stay with the reason "runtime does not answer";
- `harness worktree-remove`: the same refusal reason.

`harness health` shows the runtime state in the `orchestration.runtime` check, with a "how to fix"
line. The web console shows a "Runtime" indicator in the header and the start command on the
orchestration pages. In Claude Code, the
[autostart](../guides/orchestration/operations.md#runtime-autostart) hook starts the runtime. In
Codex and on Windows, keep the process running yourself: in a separate terminal or as a user
service. An example for `systemd --user`:

```ini {.ah-code-wrap}
# ~/.config/systemd/user/harness-runtime.service
[Unit]
Description=harness-runtime serve

[Service]
ExecStart=/abs/path/to/harness-runtime serve --repo /path/to/repository
Environment=PATH=/usr/local/bin:/usr/bin:/bin
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash {.ah-code-wrap}
systemctl --user daemon-reload
systemctl --user enable --now harness-runtime.service
```

The service has its own environment, not the environment of your shell:

- **`PATH`.** Give the absolute path to `harness-runtime` in `ExecStart`. For the container
  executor, add the directory of `docker` or `podman` to `Environment=PATH=`.
- **`XDG_RUNTIME_DIR`.** systemd sets `/run/user/<uid>` for the service. The clients look for the
  socket in the same directory, so the shell where the agent and the coordinator run must have the
  same value. If the shell has no such variable, the runtime and the clients diverge: the client
  looks for the socket in `/tmp/harness-<uid>`.

## 6. Everyday work {#daily-work}

After installation, work goes ticket by ticket: `/implement` or `/fast-implement` brings a ticket to
a branch, and `/to-pull-requests` opens the PR. The four processes below complement this flow.

### Fixing a bug {#fix-bug}

A bug is fixed through a bugfix batch rather than an ordinary ticket, because its cause has to be
proved first. The [`/fix-bug`](../skills/fix-bug.md) command works only in a project with the
`backend-orchestration` opt-in; without it, use `/fast-implement`.

```text
/fix-bug #<ID>
/fix-bug #<ID> --target integration=integration/<branch>
/fix-bug #<ID> --target hotfix
```

1. **Ticket.** The ticket carries the `type::bug` label (the fix goes to the epic's integration
   branch) or `type::hotfix` (the fix goes to `release/X.Y` of a released line). `--target`
   changes the target; the command changes the label, attaches the bug to an epic or creates
   `release/X.Y` from the line's tag only after your confirmation.
2. **Diagnostician.** The `diagnostician` role writes a red test that must fail on base. A test
   that is green on base is rejected.
3. **Cause.** The developer starts only after the `confirm-cause` decision. The `auto` policy takes
   it itself when the cause matches; a hotfix always waits for a human.
4. **Fix.** The developer fixes the code, the `changelog` stage adds a `patch`/`Fixed` fragment,
   then review, QA and publish follow. `/to-pull-requests --target` opens the PR into the batch
   target.

If the cause is still unclear, start with [`/diagnosing-bugs`](../skills/diagnosing-bugs.md): it
builds a red feedback loop and finds the cause before any code change.

### Releasing {#release}

Only a release changes the version and `CHANGELOG.md`, so ticket PRs never conflict on them
([release model](../agents/releases.md), ADR 0053).

- **A fragment in every PR.** A ticket PR that changes user-visible behavior adds a
  `changelog.d/<issue>.md` file: a version bump (`major`, `minor`, `patch`), a Keep a Changelog
  category and one entry. A documentation-only PR needs no fragment. CI rejects a ticket PR
  without a fragment and a ticket PR that edits `CHANGELOG.md` or the version.
- **Release.** The [`/release`](../skills/release.md) command releases `base_branch`, and
  `/release --line X.Y` releases `release/X.Y`. It shows the plan: the current and new version,
  the version files and every fragment. After the first confirmation it creates the release
  ticket and branch, assembles the `CHANGELOG.md` section, deletes the fragments and bumps the
  version. After the second it opens the PR. A human merges the PR, and only after full green CI.
- **Publication.** After the merge, the publication workflow creates the `vX.Y.Z` tag and the
  GitHub Release. A release of `release/X.Y` then returns to `base_branch` and the integration
  branches through Sync-PRs.

The `release` object in `.harness/project.json` sets the version files:

```json
{
  "release": {
    "version_files": ["VERSION", "pyproject.toml"],
    "changelog": "CHANGELOG.md"
  }
}
```

Without it, the command looks for one version file in the repository root and stops when it finds
several.

### FMEA and RCA {#fmea-rca}

The harness separates errors with a verified recovery from all others.

- **The [FMEA catalog](../concepts/fmea.md)** stores analyzed failure modes: how a failure shows,
  how to detect it and how to recover. When an error's output contains the line
  `FMEA: <guid> (<title>)`, the agent applies the entry's `recovery` and retries the step itself,
  at most twice.
- **[Stop and RCA](../concepts/error-stops.md).** An error without an `FMEA:` line, or its third
  occurrence, is a stop. The agent leaves the work as it is, runs RCA through `/diagnosing-bugs`
  (up to five evidence-backed "why" steps) and writes a draft to `docs/tasks/rca-<slug>/`. When
  the root cause is in the harness, the agent files a bug ticket at once and takes the next free
  ticket of the epic.
- **A new catalog entry.** The RCA draft proposes an FMEA entry for the harness catalog. The entry
  enters the catalog together with a recovery test, and after a harness update the same failure
  no longer stops the agent.

### Engineering standards library {#standards}

The [engineering standards library](../guides/standards-library.md) gives the `architect`,
`developer` and `code-review` roles one source of rules on architecture, style and code quality for
Python and C#. The architect relies on it when designing, the developer gets the applicable rules
in the task's Context Package, and code-review checks the Standards axis against them.

```bash {.ah-code-wrap}
harness standards rag-install
harness standards search "error handling and retry"
harness standards eval
```

`rag-install` downloads the pinned ONNX embedding model to a local cache; without it, search uses
only the FTS5 full-text index. The optional `standards_rag` section in `.harness/project.json` sets
the search options, and `harness health` shows the state of the index and the model
(`standards.rag`, `standards.rag_model`).

## Next

- [Workflow](../guides/workflow.md)
- [CLI and configuration](../reference/cli.md)
- [Architecture overview](../architecture/overview.md)
- [Rust runtime](../architecture/runtime.md)
- [Reference](../reference/index.md)
- [Web console](../demo/index.md)
