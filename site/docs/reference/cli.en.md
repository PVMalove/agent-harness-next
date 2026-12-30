# CLI and configuration

Every command has the form `harness <command> <repo> [flags]`, where `<repo>` is the path to the target project, not
necessarily the current directory. Harness itself does not become a dependency of the project: it works on the
repository at that path and copies a verifiable snapshot into it.

## Commands

| Command | What it does | Writes to disk |
| --- | --- | --- |
| `init` | First installation into a project that has no harness | yes |
| `adopt` | Installation over a project that already has its own skills with the same names | yes |
| `diff` | Compares the project with the locked snapshot | no |
| `update` | Pulls in a new version of the capability; on a version-3 ledger with `--approved-by`, `--approved-at` and `--reason` it runs `harness-runtime migrate` ([upgrade to 2.0](../guides/upgrade-2-0.md)) | yes |
| `registry` | Rebuilds the project skill registry | yes |
| `lock-project-skills` | Fixes the hashes of the skills that the project itself owns | yes |
| `fmea show` | Prints an [FMEA catalog](../concepts/fmea.md) entry by `title` or GUID from the harness clone's `.harness/fmea.db`; takes no `<repo>` | no |
| `standards index/search/eval/validate/lock-local/verify-local/rag-install/rag-runtime-install` | [Engineering standards library](../guides/standards-library.md): index, search, catalog validation, local standards and vector search installation | `index`, `lock-local`, `verify-local`, `rag-install` — yes; `rag-runtime-install` — into the Python that runs harness; `search`, `eval`, `validate` — no |
| `memory build/search/rebuild/sync/eval` | Local memory index and pointers to allowed sources | `build`, `rebuild`, `sync` — yes; `search`, `eval` — no |
| `parsers status/install` | Project graph parsers: bundle state and language installation | `install` — yes; `status` — no |
| `health` | Diagnostics of the installation and the environment | only with `--fix` |
| `context-budget` | Estimates the start context per runtime and profile | no |
| `flows` | Validates `.harness/flows.json` and prints the selected flow; `--flow` takes precedence over `default_flow` | no |
| `workflow-overlays` | Validates `workflow_overlays` in `.harness/orchestration.json` and prints the resolved slots; `--manifest` substitutes the set from a JSON or YAML file | only with `--manifest` and `--apply` |
| `catalogs` | Prints the project's catalog sources, their access mode and presets; `--source` keeps one source | no |
| `presets` | Shows which configuration files a team preset would change; the source is a `--manifest` file or a catalog entry given by `--catalog` and `--entry` | only with `--apply` |
| `runtime-events` | Writes the events of `.harness/runtime-events.json` into the hook files of the selected runtimes and leaves foreign entries alone; `--list-adapters` prints the supported runtimes | yes; no with `--list-adapters` |
| `mcp` | Serves read-only tools over stdio as an MCP server: skills, installed artifacts, Repo Map, Context Package and the accepted QA result | no |
| `ticket-status` | Moves a spec's ticket to a task-board column: replaces its `status::*` label on GitHub, GitLab or in the local tracker when the transition is allowed | only for the local `.scratch/` tracker |
| `list` | List of installed skills | no |
| `inventory` | Shows the origin and state of skills, hooks, templates and discovery links; `--json` prints a machine-readable report | no |
| `cleanup` | Plan and removal of disposable `.harness` data and abandoned container resources | only with `--apply`; `--mode hard` also requires `--confirm HARD` |
| `worktree-remove` | Removes a managed worktree and keeps the branch | yes |
| `branch-delete` | Deletes the local branch of a merged ticket: the branch matches `branch_pattern`, no worktree has it checked out, and its tip is reachable from `refs/remotes/origin/*` or is the head of a merged PR/MR; a refusal names the unmet condition | yes |
| `allow` | Shows the action a hook stopped and asks whether to allow it once; the answer of the hook names `<code>`. Only a person answers, in their own terminal; no `<repo>` is needed | yes, in the user state directory |
| `run` | Starts an AI (`codex`, `gemini`, `antigravity`, `grok`, `cursor`) in the current project so that the hooks also check the `git`, `gh`, and `glab` calls inside its scripts ([call-guard](../hooks/call-guard.md)). The AI gets the other arguments; no `<repo>` is needed | no |
| `worktree-venv` | Links an issue worktree's `.harness/.venv` to the main checkout's venv when `uv.lock` and `pyproject.toml` match | yes |
| `worktree-skills` | Points a user worktree's `.claude/skills` and `.agents/skills` links at the main checkout's `interactive` profile; `--clear` restores the original links | yes, in the worktree |
| `worktree-profile` | Gives a worktree individual managed links of a `.harness/flows.json` profile's resources (`--profile`), returns the full set (`--reset`), or finishes an interrupted switch (`--recover`) | yes, in the worktree |
| `resource-snapshots` | Lists the immutable resource snapshots of worktree profiles with their holders; `--prune` removes those nothing holds | only with `--prune` |
| `self-update` | Moves the harness clone this CLI runs from to the latest commit of an `origin` branch (`--ref`, default `origin/HEAD`); takes no `<repo>` | yes, in the harness clone |
| `uninstall` | Plan and full removal of harness from the project; changed files are saved in `.harness-uninstall-backup/` | only with `--apply --confirm UNINSTALL` |
| `console` | Interactive console: TUI; `--web` starts a server | through the selected commands |
| `console-server` | Starts the console server without the interactive shell | no |

## Which command to choose

| | `init` | `adopt` |
| --- | --- | --- |
| When | The repository has no harness at all | The project already has its own skills under the names of the selected capability |
| Requirement | Fails if the snapshot is already installed | Does not require an empty project: keeps project skills outside the capability |
| Conflict with skill directories | Fails without a bypass flag | `--replace-conflicts` replaces only the conflicting names |

| | `diff` | `update` |
| --- | --- | --- |
| Writes to disk | no, report only | yes |
| Exit code | `0` clean, `1` there is a divergence | `0` on success, otherwise an error |
| Local edits | shows them as a divergence and does not touch them | refuses without a flag; `--force-managed-files` overwrites the snapshot, `--force` — the snapshot and seed files |

The [update guide](../guides/update.md) describes the update order and the overwrite flags.

The capability defines the content of the snapshot. The builds: `project-foundation`,
`mattpocock-suite`, `engineering-suite`, `backend-orchestration`. Without `--capability`, `project-foundation`
is installed. `engineering-suite` extends `mattpocock-suite`, and `backend-orchestration` extends
`engineering-suite`.

Standards are added on top: `standards-core` installs the common rules and the `standards` skill, while
`standards-python` and `standards-csharp` extend it with language rules. The `--capability` flag is
repeatable, so standards are installed together with the selected build.

## The `.harness/project.json` configuration

The contract is strict: an unknown field is an error, not a warning. `language`, `base_branch`,
`branch_pattern`, and `qa_gate_commands` are required; the other fields are optional. Each field is read by its own
consumer.

| Field | Purpose |
| --- | --- |
| `$schema` | Link to the project configuration schema |
| `language` | Output language (`ru` or `en`): code-review reports and the PR body template |
| `base_branch` | Release branch: epic integration branches start from it; it is also the base for work without an epic |
| `branch_pattern` | Regular expression for the issue branch name |
| `qa_gate_commands` | Commands of the full local quality run |
| `shell` | Shell for `qa_gate_commands`: `bash` or `powershell` |
| `tracker` | Project tracker: `type` (`github`, `gitlab`, `local`), `host`, `project` |
| `ci_required_checks` | Names of CI checks whose evidence is accepted instead of local QA |
| `test_paths` | Relative glob paths of tests: the only write zone of test-author; without the field, test-author is off |
| `test_runner` | Command that runs a single test in isolation; together with `test_paths`, required for test-author |
| `test_author` | Executor of the short test-author route: `runtime`, `model`, `effort` |
| `hook_policy` | Hooks policy: `profile` (`minimal`, `standard`, `strict`) and `escalations` |
| `story_points` | Estimation scale and thresholds for routing to `pipeline::fast` / `pipeline::full` |
| `memory` | Enables the local project memory |
| `memory_policy` | Allowed sources, redact rules, threshold, and memory budget |
| `pr_checklist` | Up to 32 single-line project questions that PR preparation answers |

Inside `tracker`, only `type`, `host`, and `project` are allowed. Certificates, proxies, and credentials
are not written here: they stay in the personal configuration of the tracker CLI. Inside `hook_policy`, escalations
only raise the profile for paths and roles; the validator rejects an escalation weaker than the base profile.

## CI evidence

The `ci_required_checks` field is a list of unique non-empty names of CI checks. When all of them
pass, the coordinator accepts the evidence from the tracker instead of a repeated full local QA run. An
empty or missing field means that CI evidence is not configured and local QA is required.

The names in `ci_required_checks` are full checks: `verify`, `rust` and the other jobs that
`verify.yml` runs for a pull request into `master`. Do not list `-light` names there: the
`verify-light` job runs only for a pull request into `integration/**`, and `collect-ci` answers such
a check with the reason `light_check` when the pair requires full QA. The field lives in the local
`.harness/project.json`, which is not committed. The operator sets it once when enabling CI
evidence and describes that step in the pull request text (ADR 0016, addendum #937).

```bash
python3 .harness/orchestration/coordinator.py --repo . integration collect-ci \
  --pull-request 42 --record <record-id>
```

The command collects CI evidence for the merged result of the pull request and records only
completed evidence: passed or failed. If the required set is incomplete, the command
writes nothing and reports that a local run is needed: `local_qa_required: true`. The full
local run then stays mandatory — half of the set cannot be accepted.

The next step for an integration record is named by:

```bash
python3 .harness/orchestration/coordinator.py --repo . integration next --ticket 42 --branch feature/issue-42-csv
```

## health

`harness health <repo>` without flags changes nothing. Each check is marked `ok`, `warn`, `fail`, or
`skipped`; on `fail` the command prints the reason and the fix command.

| Flag | What it does |
| --- | --- |
| no flags | Files, directories, environment, and project graph |
| `--fix` | Creates missing `.harness` directories and rebuilds a stale skill registry; does not touch worktrees |
| `--online` | Adds tracker checks: CLI authorization, remote availability, permissions, and labels (up to 10 s per check); without the flag, every `tracker.*` check except `tracker.project` is skipped |
| `--json` | Machine-readable report for scripts and dashboards |

The "Orchestration" group appears only when `backend-orchestration` is installed: it shows
the authority (`runtime-store`) and the schema version, unfinished batches, dispatches without activity, and
unaccounted worktrees.

## context-budget

`harness context-budget <repo>` prints a source → token estimate table for Claude Code and Codex: the
instruction file (`CLAUDE.md` with expanded `@` imports for Claude Code, `AGENTS.md` for Codex),
`.claude/rules/*.md`, skill metadata, and the descriptions of `.claude/agents/*.md`. A skill whose
explicit invocation is hidden counts as 0 in the runtime where that hiding is confirmed. The table
covers the full skill set and, when `.harness/skill-profiles.json` exists, the `interactive`,
`worker.default`, and role profiles; with `context_window_tokens` it shows the share of the window.

The estimate is an upper bound from the calibrated estimator, whose version the header prints; it is
not provider billing. The "outside the project" row shows the user's global profile
(`~/.claude/CLAUDE.md`, `~/.claude/skills`, `~/.agents/skills`) and is excluded from the total. MCP is
not measured. `--json` prints the same structure. The command writes nothing and exits with code 0 even
over budget; the `files.context_budget` check of `harness health` compares the totals with the budget.

## flows

`harness flows <repo> [--flow NAME]` validates [`.harness/flows.json`](../getting-started/settings/index.md#flows)
before any run. Without the file the command prints `{"source": "builtin"}`: the built-in pipeline
applies. With the file it first validates the whole file, then selects the flow from `--flow`, or
`default_flow` without the flag, and prints JSON with `flow`, `selected_by` (`explicit` or
`default`), `start` and `stages`. `--flow builtin-backend` shows the standard stages and needs no file;
with [mutation QA](../guides/custom-flows.md#mutation-qa) enabled, they include `mutation-qa`.
A schema error, an unknown flow, or `--flow` with another name and no file ends
the command with a non-zero code and the list of every problem found. The command writes nothing;
the `files.flows` check in `harness health` reports the same result.

## worktree-skills

`harness worktree-skills <repo> <worktree>` gives a user worktree the same skill set as the main
checkout: the worktree's `.claude/skills` and `.agents/skills` links point at
`<repo>/.harness/skill-profiles/<interactive>`. The command sets `skip-worktree` on a tracked link in
the worktree index and creates a missing link when Git ignores it, so `git status` stays clean. It
records the original link targets and index flags once in the worktree's git directory; a repeated run
changes nothing. `--clear` returns the links and the `git ls-files -v` output to their state before the
command.

The command refuses with code 1 and a `remedy` when the worktree is not registered in `git worktree
list` of `<repo>`, when the profile directory is missing (`harness health --fix <repo>` builds it), or
when Git neither tracks nor ignores a link path. Without an `interactive` profile in
`.harness/skill-profiles.json` it reports so, exits with code 0, and leaves the links untouched.
SessionStart does not run the command. A profile narrows the startup context, not access: an agent can
still read any `SKILL.md`.

## worktree-profile

`harness worktree-profile <repo> <worktree> (--profile <name> | --reset | --recover)` manually applies
a resource profile from `profiles` in `<repo>/.harness/flows.json` to a registered worktree. Each
resource gets an individual managed link: a skill in `.claude/skills` and `.agents/skills`, a rule in
`.claude/rules`, an agent in `.claude/agents`; all four roots become directories, so an empty profile
leaves them empty. A repeated run with the same profile answers `unchanged`. `--reset` removes the
managed links and returns the roots to their original state, and `--recover` brings an interrupted
switch to the previous or the new profile.

The links point not at the source but at an immutable snapshot of the profile's resources in
`<repo>/.harness/.sandboxes/resource-snapshots/<id>/`, so editing a source does not change what the
agent sees until the profile is applied again. Applying it again after a source change creates a new
snapshot and answers `applied`.

The answer is JSON with `status` (`applied`, `unchanged`, `reset`, `not_applied`, `recovered` or
`refused`), `worktree`, `profile`, `snapshot` (the snapshot id) and `links`; the `restored` field
lists a damaged snapshot that the command restored from the same bytes. Before the first write the
command validates the whole `flows.json` and refuses with code 1 and a `remedy` when the profile is
unknown, a resource is missing, a local path leaves the project after link resolution, the runtime
cannot load a resource, two resources give one link name, a skill references a sibling skill outside
the profile, a Git source is unavailable or holds a submodule, a symbolic link or Git LFS, a user
entry takes the name of a future link, a root is a foreign link or a worker session link, Git does
not ignore a link path, another switch runs, `worktree-skills` is applied to the worktree, or the
journal of an interrupted switch belongs to another host. See
[Worktree resource profile](../agents/worktrees.md#worktree-resource-profile) for details.

The `files.worktree_profile` check in `harness health` shows the profile state: `skipped` without a
profile, `ok` for a settled profile, `warn` for user entries in the profile roots, and `fail` for a
damaged profile, an interrupted switch, or an unreadable manifest. In a worktree with a profile,
`files.discovery_links` does not require the `.claude/skills` and `.agents/skills` links, and
`harness init`, `adopt` and `update` leave these roots as they are.

## resource-snapshots

`harness resource-snapshots <repo> [--prune]` lists the worktree profile resource snapshots in
`<repo>/.harness/.sandboxes/resource-snapshots/`. The answer is JSON with `store` and `snapshots`:
each snapshot has an `id`, a `status` (`ok`, `corrupted` or `missing`) and `holders`, the worktrees
(`worktree:<name>`) and runs (`run:<name>`) that keep it. An applied worktree profile keeps its
snapshot, also for a worktree whose directory was deleted, and so do the journal of an interrupted
switch and a run pin.

`--prune` removes snapshots that nothing holds and leftovers of an interrupted build, and adds a
`removed` field to the answer. When a manifest, journal or pin cannot be read, the command refuses
with code 1 and a `remedy` and removes nothing. `harness cleanup` leaves snapshots alone.

## Project memory

`harness memory` works offline and makes no network calls.

```bash
python3 harness/bin/harness.py memory build /path/to/repository
python3 harness/bin/harness.py memory search /path/to/repository "правила ретраев"
python3 harness/bin/harness.py memory rebuild /path/to/repository
```

Search returns pointers — the title, status, path, and hash of the source — not the document text:
open the source only when needed. The index is derived: deleting it loses nothing, and
`rebuild` restores it from scratch. Without an explicit allowlist in `memory_policy`, nothing
is indexed.

## FMEA catalog

`harness fmea show <title|id>` reads the SQLite file `.harness/fmea.db`, built from
`harness/fmea/catalog.toml` in the harness clone, and prints the `FMEA: <guid> (<title>)` line and
the fields `mode`, `detection`, `recovery`, `test` and `residual_risk`. The file is never committed;
when it is missing, the command refuses and names the build command.

```bash
python scripts/fmea_catalog.py db
python3 harness/bin/harness.py fmea show git-timeout
```

The catalog format and entry rules are on the [FMEA catalog](../concepts/fmea.md) page.

## Repo Map

Repo Map builds the project graph with tree-sitter parsers. `parsers status` shows the state of the parser
bundle, and `parsers install --language <language>` downloads the pinned wheels and builds the bundle; the
languages are `python`, `typescript`, `javascript`, `go`, `java`, `csharp`, and the flag is repeatable. Without parsers, the project graph degrades explicitly: checks
show this on a separate line and do not silently narrow the impact of changes.

```bash
python3 harness/bin/harness.py parsers status /path/to/repository
python3 harness/bin/harness.py parsers install /path/to/repository --language python
```

## Coordinator

When `backend-orchestration` is installed, the project gets
`.harness/orchestration/coordinator.py` — the orchestration CLI. Orchestration state is read only through its
commands; commands marked read-only change nothing. The `harness-runtime serve` process holds the state: while it
is not running, orchestration commands refuse with `[runtime_unavailable]`.

| Group | Purpose |
| --- | --- |
| `config` | Validation and normalization of the orchestration configuration |
| `ledger` | Integrity of the audit chain, lock, status |
| `runtime` | Query to the runtime process: handshake and state |
| `batch` | Batch lifecycle: plan, approval, reports, decisions |
| `dispatch` | Launch, observation, and stopping of roles |
| `qa` | QA run and its evidence |
| `integration` | Integration record, CI evidence, next step |
| `risk` | Change risk assessment |
| `context-package` | Registration of a deterministic context package |
| `report` | Intake of role reports (`report submit`) and the report policy steps (`report complete`) |
| `recovery` | Status, reload, resume, fix, and abort of a stopped batch |
| `worktree` | Issue worktree creation and removal, the in-process writer commit, rebase, and merge through the runtime, session access preparation and check |

The gate order and batch handling are described in the [`/implement`](../guides/implement.md) guide.

## Console

`harness console <repo>` starts the interactive console: tasks, orchestration, reports, and
recovery. The console is beta. It needs `uv`, and the first run downloads dependencies, so network
access is required. If `uv` is not in `PATH`, the command shows the `harness health` report.

`--web` starts the console server or finds a running one, prints a URL with a token, and opens the browser; `--no-open` prints the
URL without opening it. The console server is the same interface as the TUI, but for the browser: thin
endpoints and a React/TS client.

## Next

- [“/implement”](../guides/implement.md)
- [QA gate and Release Gate](../guides/qa-gate.md)
- [Labels](labels.md)
- [Reference](index.md)
