# Skill discovery and profiles

Each runtime finds the project skills through links to `.harness/skills/`, which holds the installed
set. This page explains which links a runtime reads, how a profile narrows the set, and which skills a
subagent, an external worker, and a separate worktree see. [Hooks](hooks/index.md) connect
separately, through the settings files of the runtime.

| Runtime | Project path | Global `start-project` and `integrate-project` |
| --- | --- | --- |
| Claude Code | `.claude/skills` → `.harness/skills` | `~/.claude/skills/start-project`, `~/.claude/skills/integrate-project` |
| Codex | `.agents/skills` → `.harness/skills` | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` |
| Gemini CLI | `.agents/skills` → `.harness/skills` (`.gemini/skills` is not created) | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` (`~/.gemini/GEMINI.md`) |

`harness init`, `adopt`, and `update` create or check the project links and write
`.harness/skills/REGISTRY.md` with the names, paths, and descriptions of the installed set.
`harness health` checks the integrity of the files and links. `bin/install-global.py` creates
the global profile and the links to `global-skills/start-project` and `global-skills/integrate-project`
for the selected runtime.

Skill discovery does not load the full body of a skill in every session: the runtime uses
the metadata to choose, and then reads the matching `SKILL.md`. The pinned
upstream files are preserved byte for byte; their frontmatter and invocation settings remain part of
the original skill. Project-owned integrations are described in `.harness/integrations.json` with
the path, SHA-256, runtime target, and activation check; secret values are not stored there.

The runtimes receive the project rules in `.claude/rules/` differently. Claude Code loads them
automatically. Codex and Gemini CLI do not read that directory and support no path-scoped rules:
`AGENTS.md` (for Codex) and `GEMINI.md` (for Gemini CLI, importing `@AGENTS.md`) tell them to read
each file in `.claude/rules/` at the start of every session. This is an explicit read through a
pointer, not automatic loading or enforcement.

Project hooks connect to the same runtimes, but not through links to `.harness/skills/`:
`harness init`, `adopt`, and `update` merge the managed entries into `.claude/settings.local.json` for
Claude Code, `.codex/hooks.json` for Codex, `.gemini/settings.json` for Gemini CLI,
`.agents/hooks.json` for Antigravity, `.grok/hooks/agent-harness.json` for the `grok` terminal, and
`.cursor/hooks.json` for the Grok Build app, formerly Cursor, and they do not touch user entries. Every
entry runs the same command, `guard.sh`, so one rule table checks commands, file edits, and MCP calls in
every AI.

An AI runs the project hooks only after it trusts them:

- Codex: the `.codex/` layer and each entry by hash;
- Gemini CLI: the project folder in `~/.gemini/trustedFolders.json` with the status `TRUST_FOLDER`;
- Antigravity and the Grok Build app: the project folder;
- `grok`: the project folder, with the command `/hooks-trust` or a start with `--trust`.

The `hooks.policy` check in `harness health` shows the connected and missing hooks of every AI, and
`hooks.activity` shows whether they answer and in which AIs they have never run.
For details, see [install-and-update](hooks/install-and-update.md).

Antigravity and Cursor also look for skills in `.agents/skills`. Narrowing the set with a profile is
verified for Codex, Gemini CLI, and Antigravity. For Claude Code it is not guaranteed: in a linked
worktree without the `.claude/skills` link, it finds the full set of the main checkout. For Cursor it
was not checked. `harness runtime-events . --list-adapters` shows the current status in the
`profile_isolation` field.

## Skill profiles {#skill-profiles}

A [skill profile](getting-started/settings/skill-profiles.md) narrows the set the runtime sees in the
main checkout without removing skills from `.harness/skills/`. The optional `.harness/skill-profiles.json` file describes the profiles;
`harness init`, `adopt`, and `update` install its JSON Schema next to it as
`.harness/skill-profiles.schema.json`.

The same commands build the profiles with one function: for each profile they create
`.harness/skill-profiles/<profile>/` with links to the skills in `.harness/skills/` and its own
`REGISTRY.md`, and they write the resolver result to `.harness/skill-profiles.lock.json`. When the file
sets `interactive`, the `.claude/skills` and `.agents/skills` links point to
`.harness/skill-profiles/<interactive>`; without `interactive` or without the profiles file they point
to `.harness/skills` as before. An invalid file stops the command with exit code 2 before the first
write, so already built directories stay unchanged.

`update` switches a discovery link that Harness created without `--force`. It does not replace a
foreign link or a directory in that place and names the path. The `files.skill_profiles` check of
`harness health` reports `warn` when the profile directories or the resolved file diverge from the
configuration, and `harness health --fix` rebuilds them with the same function as `harness update`.
A profile is not an access boundary: a skill outside the profile stays in `.harness/skills/`, and
`files.skill_snapshot` does not count the narrowed set as drift. `harness uninstall` removes the
profile directories, the resolved file, and the schema; `.harness/skill-profiles.json` is kept in the
backup.

### Subagents and in-process roles

A Claude Code subagent inherits the skill list of its parent session: its first request carries the
same `Skill` tool and skill descriptions as the parent's request. This was verified on Claude Code
2.1.332. Therefore a subagent cannot get its own profile: `harness update`
does not write the `skills` field into the frontmatter of `.claude/agents/*.md`, and the subagent
sees the set of the session that started it, including the skills outside the project.

In Claude Code, an orchestration role with `transport: in-process` runs as a subagent of the
coordinator session in the main checkout. Therefore it sees the `interactive` profile, or all of
`.harness/skills/` without it. The `worker.roles` and `worker.default` profiles from
`.harness/skill-profiles.json` do not narrow its set, although `dispatch create` pins a snapshot of the
role profile in the brief. These profiles are meant for an external worker with
`transport: external`: the worker adapter builds that worker's set from the brief snapshot (see
"External worker"). Here, too, a profile does not restrict access: the subagent can read any
`SKILL.md` by its path.

### External worker

An external worker with `transport: external` gets its role profile from the brief: `dispatch create`
pins in it the `skill_profile` snapshot with the SHA-256 of every `SKILL.md`. Before the launch, the
worker adapter (`claude_worker.py`, `codex_worker.py`, `gemini_worker.py`, or `antigravity_worker.py`)
checks the SHA-256 of each `SKILL.md` in the main checkout against the snapshot. If a skill changed after the approval, the adapter refuses the
launch and advises proposing the dispatch again (`coordinator.py dispatch propose`), so the worker
never gets a set that a human did not approve.

The adapter then builds the session directory `.harness/.sandboxes/skill-sessions/<dispatch>/` with
links to the profile's skills in `<main>/.harness/skills/` and saves the original state of the issue
worktree's `.claude/skills` and `.agents/skills` links in its `state.json`. The adapter sets the
`skip-worktree` flag on a tracked link and points the link at the session directory, and it creates
an absent link: without a link in a linked worktree, Claude Code finds the main checkout's set
through Git. Therefore `git status` of the worktree stays clean, and the
switched links never reach `changed_files`. The adapter does not create a link that Git neither
tracks nor ignores: it refuses the launch and advises adding the path to `.gitignore`.

After the worker exits, the adapter returns the original targets and flags and removes the session
directory. It does the same when the runtime stops the worker with SIGTERM, for example at its
deadline. If the adapter was killed or crashed, `dispatch cancel --runtime-stopped` and recovery
(`batch resume-stop`, `batch rewind`) restore the links from `state.json`.
`dispatch publish` refuses when any batch commit changes `.claude/skills`, `.agents/skills`, or
`.gemini/skills`, and advises restoring the link and rebuilding the commit. When a project manually
creates `.gemini/skills`, the adapter switches and restores it in the worktree without
creating it when absent.

In two cases the adapter does not apply the profile: the worker sees the full set, and the reason
goes to stderr. A brief with `rebase_target_commit` (the rebaser and a developer-retry on the
`rebase-fix-forward` route) runs without the profile, because with `skip-worktree` set a rebase stops
when the target branch changes the links. The container executor (`HARNESS_EXECUTOR=docker`) also
runs without the profile: the session links point at host paths that may not exist in the container.
A profile does not restrict access: the worker can read any `SKILL.md` by its path.

## Resource profile in a worktree {#worktree-profiles}

A profile helps when an agent needs only a part of the skills, rules, and agents in one branch. There
are two commands, and they do not work together:

| Command | What it changes | How to return the full set |
| --- | --- | --- |
| `harness worktree-skills <repo> <worktree>` | gives the worktree the same `interactive` skill profile as the main checkout | `--clear` |
| `harness worktree-profile <repo> <worktree> --profile <name>` | gives the worktree the skills, rules, and agents of a profile from `.harness/flows.json` | `--reset` |

```bash
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --profile docs
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --reset
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --recover
```

Without the command, a worktree sees the full set. The exception is
[your own flow](guides/custom-flows.md): before a worker starts, the coordinator itself applies the
profile pinned to the stage, or removes the previous one when the stage has no profile. If a switch was
interrupted, run `--recover`. Until then, no worker starts in the worktree. The
`files.worktree_profile` check shows a damaged profile; run `harness health` on the worktree itself.

A profile saves context but does not restrict access: the agent can still read any project file. The
rules of the links, the refusals, and the compatibility are described in the section
["Resource profile in a worktree"](agents/worktrees.md#worktree-resource-profile) of the worktree
instruction.

## Resource snapshots {#resource-snapshots}

`worktree-profile` points the links not at the source files but at their immutable copy in
`.harness/.sandboxes/resource-snapshots/<id>/`. So an edit of a skill does not change what the agent
sees until you apply the profile again. Before a worker starts, its adapter checks the snapshot: if a
file changed or is missing, the launch stops. A repeated `--profile` restores the snapshot.

```bash
harness resource-snapshots .
harness resource-snapshots . --prune
```

The first command shows each snapshot, its state (`ok`, `corrupted`, or `missing`), and what holds it:
a worktree (`worktree:<name>`) or a batch with a flow (`run:<name>`). The second one removes only the snapshots that nothing holds.
`harness cleanup` does not touch snapshots.

## See also {#see-also}

- [Skill profiles](getting-started/settings/skill-profiles.md): the fields of `.harness/skill-profiles.json` and examples.
- [Flows: overview and structure](guides/custom-flows.md): how to describe resources and profiles in `.harness/flows.json`.
- [Roles and transport](getting-started/settings/orchestration/roles.md): how an external worker differs from an in-process role.
- [Worktrees](agents/worktrees.md): how to create a worktree and prepare its environment.
- [CLI](reference/cli.md): the full list of flags and refusal codes.
- [Install and update hooks](hooks/install-and-update.md): how to connect hooks to each AI.
